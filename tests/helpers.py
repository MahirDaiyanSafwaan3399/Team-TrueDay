"""Builders for test events."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from nightwatch import engine as eng

DHAKA = timezone(timedelta(hours=6))
BASE = datetime(2026, 12, 10, 22, 0, 0, tzinfo=DHAKA)


def ts(minutes: float) -> str:
    return (BASE + timedelta(seconds=round(minutes * 60))).isoformat()


def customer(cid="C-1", **kw):
    c = {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
         "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
    c.update(kw)
    return c


def rule(rid, when, decision="DECLINE", reason="ACCOUNT_TAKEOVER", freeze=False, stop=False, priority=10, enabled=True):
    """A rule whose compiled form is injected into the engine's text cache."""
    text = f"__test__{rid}__{json.dumps(when, sort_keys=True)}__{decision}{reason}{freeze}{stop}"
    eng._TEXT_CACHE[text] = {"when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}
    return {"id": rid, "priority": priority, "enabled": enabled, "text": text}


def ruleset(*rules, default=("APPROVE", "NONE"), version="R-T"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]}, "rules": list(rules)}


class Night:
    """Builds events for one session with auto-incrementing seq."""

    def __init__(self, sid="S-T", accounts=None, rules=None, cap=5, gap_ms=1500):
        self.sid = sid
        self.seq = 0
        self.t = 0.0
        self.accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}]
        self.rules = rules or ruleset()
        self.cap = cap
        self.gap_ms = gap_ms

    def _env(self, etype, minutes=None, **fields):
        self.seq += 1
        if minutes is not None:
            self.t = minutes
        else:
            self.t += 1
        ev = {"session_id": self.sid, "seq": self.seq, "type": etype, "ts": ts(self.t), "received_at": ts(self.t)}
        ev.update(fields)
        return ev

    def start(self):
        return self._env("SESSION_START", 0, config={
            "night_start": ts(0), "night_end": ts(360), "hold_capacity_per_hour": self.cap,
            "gap_timeout_ms": self.gap_ms, "accounts": self.accounts, "rules": self.rules})

    def end(self, minutes=None):
        return self._env("SESSION_END", minutes)

    def rules_update(self, rules, minutes=None):
        return self._env("RULES_UPDATE", minutes, rules=rules)

    def transfer(self, amount, cp="X-9", first_seen=None, rail="NPSB", acct="A-1", cust="C-1", device="D-1",
                 geo="Dhaka", memo=None, minutes=None, **ckw):
        f = dict(customer=customer(cust, **ckw), account_id=acct, amount=amount, rail=rail, device_id=device, geo=geo,
                 counterparty={"account_id": cp, "bank": "Eastern Bank", "name": "Rakib", "first_seen": first_seen})
        if memo is not None:
            f["memo"] = memo
        return self._env("TRANSFER", minutes, **f)

    def cashout(self, amount, agent="AG-1", acct="A-1", cust="C-1", geo="Dhaka", memo=None, minutes=None):
        f = dict(customer=customer(cust), account_id=acct, amount=amount, agent_id=agent, geo=geo)
        if memo is not None:
            f["memo"] = memo
        return self._env("MFS_CASHOUT", minutes, **f)

    def card(self, amount, card="K-1", acct="A-1", cust="C-1", mode="ONLINE", minutes=None, category="GROCERY", country="BD"):
        return self._env("CARD_TXN", minutes, customer=customer(cust), account_id=acct, amount=amount, card_id=card,
                         merchant={"id": "M-1", "category": category, "country": country}, entry_mode=mode)

    def bill(self, amount, acct="A-1", cust="C-1", minutes=None):
        return self._env("BILL_PAY", minutes, customer=customer(cust), account_id=acct, amount=amount,
                         biller_category="ELECTRICITY")

    def salary(self, amount, acct="A-1", cust="C-1", minutes=None):
        return self._env("SALARY_CREDIT", minutes, customer=customer(cust), account_id=acct, amount=amount, source="ACME")

    def remit(self, amount, acct="A-1", cust="C-1", minutes=None):
        return self._env("REMITTANCE_IN", minutes, customer=customer(cust), account_id=acct, amount=amount,
                         source_country="AE")

    def login(self, success, device="D-1", cust="C-1", minutes=None):
        return self._env("LOGIN", minutes, customer=customer(cust), device_id=device, geo="Dhaka", success=success)

    def sim_swap(self, cust="C-1", minutes=None):
        return self._env("SIM_SWAP", minutes, customer=customer(cust))

    def device_change(self, new="D-2", cust="C-1", minutes=None):
        return self._env("DEVICE_CHANGE", minutes, customer=customer(cust), old_device_id="D-1", new_device_id=new)

    def reset(self, method="SMS_OTP", cust="C-1", minutes=None):
        return self._env("PASSWORD_RESET", minutes, customer=customer(cust), device_id="D-1", method=method)

    def ben_add(self, acct_id="X-9", cust="C-1", minutes=None):
        return self._env("BENEFICIARY_ADD", minutes, customer=customer(cust),
                         beneficiary={"account_id": acct_id, "bank": "B", "name": "N"})

    def verdict(self, ref, v, minutes=None):
        return self._env("ANALYST_VERDICT", minutes, ref_seq=ref, verdict=v)
