"""Night Watch engine: per-night ordering, ledger, decision pipeline, idempotency.

Design: each session (night) is a single-writer state machine. Events are applied strictly
in seq order, one at a time, inside the asyncio event loop (no awaits while state changes),
so concurrency, ordering and ledger correctness all follow from one invariant:

    the response to seq k is computed from exactly the state left by seqs 1..k-1
    (minus the seqs that were given up).

Requests whose seq is ahead of the night wait on a future; a gap timer gives up a
missing seq after config.gap_timeout_ms.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

from . import rule_parser
from .evaluator import Rule, Ruleset, parse_default, run_rules
from .keywords import FactContext, Rec
from .timeutil import hour_bucket, parse_ts
from .validation import MONEY, MONEY_IN, MONEY_OUT, validate

log = logging.getLogger("nightwatch")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

# A request never waits longer than this before the night is forced forward (HTTP limit 8 s).
MAX_WAIT_S = 6.5
ENDED_TTL_S = 30 * 60
IDLE_TTL_S = 3 * 60 * 60


def err(status: int, code: str):
    return status, {"error": code}


def payload_key(ev: dict) -> str:
    """Identity of a delivery for duplicate detection (received_at is network metadata)."""
    body = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# =============================================================================================
# Rule compilation (deterministic, cached by text)
# =============================================================================================
_TEXT_CACHE: dict[str, dict | None] = {}


def compile_rule_text(text: str) -> dict | None:
    if text in _TEXT_CACHE:
        return _TEXT_CACHE[text]
    try:
        out = rule_parser.compile_text(text)
    except Exception as e:  # noqa: BLE001 - any failure means "could not compile this rule"
        log.warning("rule text not compiled (%s): %s", e, text)
        out = None
    _TEXT_CACHE[text] = out
    return out


def compile_ruleset(rules_json) -> Ruleset | None:
    """Compile a ruleset. Returns None when it cannot be compiled at all (§1.8)."""
    if not isinstance(rules_json, dict) or not isinstance(rules_json.get("rules", []), list):
        return None
    dec, rea = parse_default(rules_json)
    rules: list[Rule] = []
    failed = 0
    enabled_total = 0
    for r in rules_json.get("rules", []):
        if not isinstance(r, dict):
            failed += 1
            continue
        rid, pri, en, text = r.get("id"), r.get("priority"), r.get("enabled"), r.get("text")
        if not isinstance(rid, str) or isinstance(pri, bool) or not isinstance(pri, int):
            failed += 1
            continue
        enabled = en is not False  # well-formed rulesets always send a boolean
        if not enabled:
            # skipped completely: never evaluated, its facts never reported
            rules.append(Rule(rid, pri, False, {"all": []}, "APPROVE", "NONE", False, False))
            continue
        enabled_total += 1
        c = compile_rule_text(text) if isinstance(text, str) else None
        if c is None:
            failed += 1
            continue
        rules.append(Rule(rid, pri, True, c["when"], c["decision"], c["reason"], c["freeze"], c["stop"]))
    if enabled_total and failed == enabled_total:
        return None
    rules.sort(key=lambda x: (x.priority, x.id))
    return Ruleset(str(rules_json.get("version", "")), dec, rea, rules)


# =============================================================================================
# Session state
# =============================================================================================
@dataclass
class Account:
    id: str
    customer_id: str
    balance: int          # available balance
    frozen: bool = False


@dataclass
class Hold:
    account: str
    amount: int
    internal_to: str | None
    status: str = "open"  # open | released | captured


@dataclass
class Pending:
    ev: dict
    key: str
    arrival: float
    futures: list = field(default_factory=list)


class Session:
    def __init__(self, engine: "Engine", sid: str, start_ev: dict):
        self.engine = engine
        self.sid = sid
        cfg = start_ev["config"]
        self.accounts: dict[str, Account] = {
            a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"]) for a in cfg["accounts"]}
        self.hold_cap: int = cfg["hold_capacity_per_hour"]
        self.gap_s: float = cfg["gap_timeout_ms"] / 1000.0
        self.holds: dict[int, Hold] = {}
        self.holds_used: dict[int, int] = {}
        self.fraud_payees: set = set()
        self.history: list[Rec] = []
        self.processed: dict[int, dict] = {}
        self.responses: dict[int, tuple[int, dict, str]] = {}   # seq -> (status, body, payload_key)
        self.given_up: set[int] = set()
        self.buffer: dict[int, Pending] = {}
        self.ended = False
        self.ruleset: Ruleset | None = None
        self.next_seq = start_ev["seq"]
        self.cur_since = 0.0
        self.last_touch = time.monotonic()
        self._timer: asyncio.Task | None = None
        self._wake = asyncio.Event()

    # ------------------------------------------------------------------ delivery / ordering
    async def submit(self, ev: dict, key: str) -> tuple[int, dict]:
        self.last_touch = time.monotonic()
        seq = ev["seq"]
        if seq in self.responses:
            status, body, k = self.responses[seq]
            if k != key:
                return err(409, "PAYLOAD_MISMATCH")
            return status, body
        if seq in self.buffer:
            p = self.buffer[seq]
            if p.key != key:
                return err(409, "PAYLOAD_MISMATCH")
            fut = asyncio.get_running_loop().create_future()
            p.futures.append(fut)
            return await self._await(fut, seq)
        if seq < self.next_seq or self.ended:
            return err(409, "STALE_SEQ")
        if seq == self.next_seq:
            status, body = self._apply_and_store(ev, key)
            self._drain()
            return status, body
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.buffer[seq] = Pending(ev, key, loop.time(), [fut])
        self._kick()
        return await self._await(fut, seq)

    async def _await(self, fut, seq):
        try:
            return await asyncio.wait_for(asyncio.shield(fut), MAX_WAIT_S)
        except asyncio.TimeoutError:
            # safety net: never let a request reach the 8 s limit
            self._force_until(seq)
            return await fut

    def _force_until(self, seq: int):
        while self.next_seq < seq and not self.ended:
            if self.next_seq in self.buffer:
                self._drain()
            else:
                self._give_up()
                self._drain()

    def _kick(self):
        self._wake.set()
        if self._timer is None or self._timer.done():
            self._timer = asyncio.get_running_loop().create_task(self._gap_loop())

    def _deadline(self) -> float:
        first = min(p.arrival for p in self.buffer.values())
        return max(first, self.cur_since) + self.gap_s

    async def _gap_loop(self):
        loop = asyncio.get_running_loop()
        try:
            while self.buffer and not self.ended:
                delay = self._deadline() - loop.time()
                if delay > 0:
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(self._wake.wait(), delay)
                    except asyncio.TimeoutError:
                        pass
                    continue
                if self.next_seq not in self.buffer:
                    self._give_up()
                self._drain()
        finally:
            if self.ended:
                self._fail_leftovers()

    def _give_up(self):
        self.given_up.add(self.next_seq)
        self.engine.wal_write({"s": self.sid, "k": "g", "q": self.next_seq})
        self.next_seq += 1

    def _drain(self):
        while self.next_seq in self.buffer and not self.ended:
            p = self.buffer.pop(self.next_seq)
            res = self._apply_and_store(p.ev, p.key)
            for f in p.futures:
                if not f.done():
                    f.set_result(res)
        if self.ended:
            self._fail_leftovers()

    def _fail_leftovers(self):
        for seq, p in list(self.buffer.items()):
            res = err(409, "STALE_SEQ")
            for f in p.futures:
                if not f.done():
                    f.set_result(res)
            del self.buffer[seq]

    def _apply_and_store(self, ev: dict, key: str) -> tuple[int, dict]:
        seq = ev["seq"]
        try:
            status, body = self.apply(ev)
        except Exception:  # noqa: BLE001 - keep the night alive whatever happens
            log.exception("failed to apply seq %s of %s", seq, self.sid)
            status, body = 200, dict(ACK)
        self.responses[seq] = (status, body, key)
        self.next_seq = seq + 1
        self.cur_since = asyncio.get_running_loop().time() if _loop_running() else 0.0
        self.engine.wal_write({"s": self.sid, "k": "e", "ev": ev})
        return status, body

    # ------------------------------------------------------------------ the bank
    def apply(self, ev: dict) -> tuple[int, dict]:
        etype = ev["type"]
        seq = ev["seq"]
        rec = Rec(seq, etype, parse_ts(ev["ts"]), ev)
        try:
            if etype == "SESSION_START":
                rules = ev["config"]["rules"]
                rs = compile_ruleset(rules)
                if rs is None:
                    dec, rea = parse_default(rules)
                    rs = Ruleset(str(rules.get("version", "")) if isinstance(rules, dict) else "", dec, rea, [])
                self.ruleset = rs
                return 200, dict(ACK)
            if etype == "RULES_UPDATE":
                rs = compile_ruleset(ev["rules"])
                if rs is not None:
                    self.ruleset = rs
                return 200, dict(ACK)
            if etype == "SESSION_END":
                self.ended = True
                return 200, dict(ACK)
            if etype == "ANALYST_VERDICT":
                self._verdict(ev)
                return 200, dict(ACK)
            if etype in MONEY_IN:
                acct = self.accounts[ev["account_id"]]
                acct.balance += ev["amount"]
                return 200, self._money_body("APPROVE", ["NONE"], [], [], acct.balance, {},
                                             f"APPROVE: incoming {etype} of {ev['amount']} credited.")
            if etype in MONEY_OUT:
                return 200, self._money_out(ev, rec)
            return 200, dict(ACK)
        finally:
            self.history.append(rec)
            self.processed[seq] = ev

    def _money_body(self, decision, reasons, matched, actions, balance, facts, explanation):
        return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                "actions": actions, "balance_after": balance, "facts": facts, "explanation": explanation}

    def _money_out(self, ev: dict, rec: Rec) -> dict:
        acct = self.accounts[ev["account_id"]]
        amount = ev["amount"]
        if acct.frozen:
            return self._money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], acct.balance, {},
                                    f"DECLINE: account {acct.id} is frozen.")
        if acct.balance < amount:
            return self._money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], acct.balance, {},
                                    f"DECLINE: available balance {acct.balance} is lower than {amount}.")

        rs = self.ruleset or Ruleset("", "APPROVE", "NONE", [])
        ctx = FactContext(rec, self.history, acct.balance, self.fraud_payees)
        try:
            res = run_rules(rs, ctx)
        except Exception:  # noqa: BLE001
            log.exception("rule evaluation failed")
            res = run_rules(Ruleset("", rs.default_decision, rs.default_reason, []), ctx)
        decision, reasons = res.decision, list(res.reason_codes)

        # step 5: analyst capacity
        capacity_note = ""
        if decision == "HOLD":
            b = hour_bucket(rec.t)
            if self.holds_used.get(b, 0) >= self.hold_cap:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                capacity_note = " Analyst capacity for this hour is used up, so it is approved."
            else:
                self.holds_used[b] = self.holds_used.get(b, 0) + 1

        # step 6: freeze
        actions = []
        if decision == "DECLINE" and res.freeze:
            actions = [{"type": "FREEZE", "account_id": acct.id}]
            acct.frozen = True

        # step 7: money effect
        internal_to = None
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            internal_to = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            acct.balance -= amount
            if internal_to is not None:
                self.accounts[internal_to].balance += amount
        elif decision == "HOLD":
            acct.balance -= amount
            self.holds[ev["seq"]] = Hold(acct.id, amount, internal_to)

        return self._money_body(decision, reasons, res.matched, actions, acct.balance, res.facts,
                                _explain(decision, reasons, res, rs) + capacity_note)

    def _verdict(self, ev: dict):
        ref = ev["ref_seq"]
        target = self.processed.get(ref) if ref < ev["seq"] else None
        if target is None:
            return
        hold = self.holds.get(ref)
        if hold is not None and hold.status == "open":
            if ev["verdict"] == "FRAUD":
                self.accounts[hold.account].balance += hold.amount
                hold.status = "released"
            else:
                hold.status = "captured"
                if hold.internal_to is not None:
                    self.accounts[hold.internal_to].balance += hold.amount
        if ev["verdict"] == "FRAUD" and target.get("type") == "TRANSFER":
            cp = (target.get("counterparty") or {}).get("account_id")
            if cp is not None:
                self.fraud_payees.add(cp)


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _explain(decision, reasons, res, rs) -> str:
    facts = ", ".join(f"{k}={json.dumps(v)}" for k, v in res.facts.items())
    if res.matched:
        head = f"{decision} by {', '.join(res.matched)} ({', '.join(reasons)})"
    else:
        head = f"{decision}: no rule matched, ruleset default ({rs.default_decision}/{rs.default_reason})"
        if reasons == ["HOLD_CAPACITY_EXCEEDED"]:
            head = f"{decision}: ruleset default HOLD ({', '.join(reasons)})"
    return head + (f"; facts: {facts}." if facts else ".")


# =============================================================================================
# Engine: routes deliveries to sessions
# =============================================================================================
class Engine:
    def __init__(self, wal_path: str | None = None):
        self.sessions: dict[str, Session] = {}
        self.wal_path = wal_path
        self._wal = None
        self._replaying = False

    # ---------------------------------------------------------------- WAL (crash recovery)
    def wal_write(self, rec: dict):
        if self._wal is None or self._replaying:
            return
        try:
            self._wal.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n")
            self._wal.flush()
        except Exception:  # noqa: BLE001
            log.exception("WAL write failed")

    def open_wal(self):
        if not self.wal_path:
            return
        import os
        os.makedirs(os.path.dirname(self.wal_path) or ".", exist_ok=True)
        if os.path.exists(self.wal_path):
            self._replay()
        self._wal = open(self.wal_path, "a", encoding="utf-8")

    def _replay(self):
        """Rebuild sessions after a restart by re-applying the logged events in order."""
        self._replaying = True
        n = 0
        lines_by_sid: dict[str, list[str]] = {}
        try:
            with open(self.wal_path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    sid = rec.get("s")
                    lines_by_sid.setdefault(sid, []).append(line if line.endswith("\n") else line + "\n")
                    if rec.get("k") == "g":
                        s = self.sessions.get(sid)
                        if s:
                            s.given_up.add(rec["q"])
                            s.next_seq = max(s.next_seq, rec["q"] + 1)
                        continue
                    ev = rec.get("ev")
                    if not isinstance(ev, dict):
                        continue
                    sid = ev.get("session_id")
                    if ev.get("type") == "SESSION_START" and sid not in self.sessions:
                        self.sessions[sid] = Session(self, sid, ev)
                    s = self.sessions.get(sid)
                    if s is None or ev["seq"] in s.responses:
                        continue
                    status, body = s.apply(ev)
                    s.responses[ev["seq"]] = (status, body, payload_key(ev))
                    s.next_seq = ev["seq"] + 1
                    n += 1
        finally:
            self._replaying = False
        # drop finished nights; keep the rest live, and compact the log to the live nights
        for sid in [k for k, s in self.sessions.items() if s.ended]:
            del self.sessions[sid]
        import os
        tmp = self.wal_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as out:
            for sid in self.sessions:
                out.writelines(lines_by_sid.get(sid, []))
        os.replace(tmp, self.wal_path)
        log.info("WAL replay: %d events, %d live sessions", n, len(self.sessions))

    # ---------------------------------------------------------------- request handling
    async def handle(self, raw: bytes) -> tuple[int, dict]:
        try:
            ev = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return err(400, "MALFORMED_JSON")
        if not isinstance(ev, dict):
            return err(400, "MALFORMED_JSON")
        code = validate(ev)
        if code is not None:
            return err(400, code)

        sid, etype = ev["session_id"], ev["type"]
        key = payload_key(ev)
        s = self.sessions.get(sid)

        if s is None:
            if etype != "SESSION_START":
                return err(400, "UNKNOWN_SESSION")
            s = Session(self, sid, ev)
            self.sessions[sid] = s
            status, body = s._apply_and_store(ev, key)
            return status, body

        if etype in MONEY:
            if ev["account_id"] not in s.accounts:
                return err(400, "UNKNOWN_ACCOUNT")
            if etype == "TRANSFER" and ev["rail"] == "INTERNAL" and ev["counterparty"]["account_id"] not in s.accounts:
                return err(400, "UNKNOWN_ACCOUNT")
        return await s.submit(ev, key)

    # ---------------------------------------------------------------- housekeeping
    def sweep(self):
        now = time.monotonic()
        for sid, s in list(self.sessions.items()):
            idle = now - s.last_touch
            if s.buffer:
                continue
            if (s.ended and idle > ENDED_TTL_S) or idle > IDLE_TTL_S:
                del self.sessions[sid]
