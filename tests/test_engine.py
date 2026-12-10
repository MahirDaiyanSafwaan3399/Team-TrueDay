"""Engine behaviour against the Problem Statement (pipeline, ledger, ordering, idempotency)."""
import asyncio
import json
import random

import pytest

from nightwatch.engine import Engine
from helpers import Night, rule, ruleset

pytestmark = pytest.mark.asyncio


async def send(e: Engine, ev):
    raw = ev if isinstance(ev, (bytes, str)) else json.dumps(ev)
    if isinstance(raw, str):
        raw = raw.encode()
    return await e.handle(raw)


async def start(e, n: Night):
    st, body = await send(e, n.start())
    assert (st, body["decision"]) == (200, "ACK")


ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


# ---------------------------------------------------------------------------------- validation
async def test_validation_errors():
    e = Engine()
    n = Night()
    await start(e, n)
    assert await send(e, b"{not json") == (400, {"error": "MALFORMED_JSON"})
    assert await send(e, b"[1,2]") == (400, {"error": "MALFORMED_JSON"})
    assert await send(e, b"\xff\xfe") == (400, {"error": "MALFORMED_JSON"})
    ev = n.transfer(100)
    n.seq -= 1
    for mutate, code in [
        (lambda x: x.pop("amount"), "MISSING_FIELD"),
        (lambda x: x.__setitem__("amount", None), "MISSING_FIELD"),
        (lambda x: x.__setitem__("amount", 0), "INVALID_FIELD"),
        (lambda x: x.__setitem__("amount", -5), "INVALID_FIELD"),
        (lambda x: x.__setitem__("amount", 10.5), "INVALID_FIELD"),
        (lambda x: x.__setitem__("amount", "100"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("amount", True), "INVALID_FIELD"),
        (lambda x: x.__setitem__("rail", "SWIFT"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("ts", "2026-12-10 23:00:00"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("ts", "2026-13-40T23:00:00+06:00"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("type", "WIRE"), "UNKNOWN_TYPE"),
        (lambda x: x.pop("type"), "MISSING_FIELD"),
        (lambda x: x.pop("counterparty"), "MISSING_FIELD"),
        (lambda x: x["counterparty"].pop("first_seen"), "MISSING_FIELD"),
        (lambda x: x["customer"].pop("home_geo"), "MISSING_FIELD"),
        (lambda x: x["customer"].__setitem__("segment", "VIP"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("seq", "2"), "INVALID_FIELD"),
        (lambda x: x.__setitem__("memo", 5), "INVALID_FIELD"),
        (lambda x: x.__setitem__("session_id", "NOPE"), "UNKNOWN_SESSION"),
        (lambda x: x.__setitem__("account_id", "A-404"), "UNKNOWN_ACCOUNT"),
    ]:
        bad = json.loads(json.dumps(ev))
        mutate(bad)
        assert await send(e, bad) == (400, {"error": code}), code
    # memo null / absent is fine; unknown extra fields ignored
    ok = json.loads(json.dumps(ev))
    ok["memo"] = None
    ok["whatever"] = {"x": 1}
    st, body = await send(e, ok)
    assert st == 200 and body["decision"] == "APPROVE"


async def test_invalid_event_does_not_take_seq_turn():
    e = Engine()
    n = Night()
    await start(e, n)
    ev = n.transfer(100)
    bad = dict(ev, amount=-1)
    assert (await send(e, bad))[0] == 400
    st, body = await send(e, ev)  # valid event with the same seq is processed normally
    assert st == 200 and body["balance_after"] == 99900


async def test_internal_transfer_unknown_counterparty():
    e = Engine()
    n = Night()
    await start(e, n)
    assert await send(e, n.transfer(100, cp="A-999", rail="INTERNAL")) == (400, {"error": "UNKNOWN_ACCOUNT"})


async def test_non_money_events_ack():
    e = Engine()
    n = Night()
    await start(e, n)
    for ev in (n.login(True), n.sim_swap(), n.device_change(), n.reset(), n.ben_add(), n.verdict(99, "LEGIT"), n.end()):
        assert await send(e, ev) == (200, ACK)


# ---------------------------------------------------------------------------------- ledger
async def test_money_in_and_out():
    e = Engine()
    n = Night()
    await start(e, n)
    st, b = await send(e, n.salary(5000))
    assert b == {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                 "balance_after": 105000, "facts": {}, "explanation": b["explanation"]}
    st, b = await send(e, n.card(105000))
    assert (b["decision"], b["balance_after"]) == ("APPROVE", 0)
    st, b = await send(e, n.bill(1))
    assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("DECLINE", ["INSUFFICIENT_FUNDS"], 0)
    assert b["matched_rules"] == [] and b["actions"] == []
    st, b = await send(e, n.remit(7))
    assert b["balance_after"] == 7


async def test_internal_transfer_credits_receiver():
    e = Engine()
    n = Night(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                        {"account_id": "A-2", "customer_id": "C-2", "balance": 0}])
    await start(e, n)
    st, b = await send(e, n.transfer(600, cp="A-2", rail="INTERNAL"))
    assert b["balance_after"] == 400
    st, b = await send(e, n.transfer(500, acct="A-2", cust="C-2", cp="A-1", rail="INTERNAL"))
    assert (b["decision"], b["balance_after"]) == ("APPROVE", 100)


async def test_hold_verdicts_and_capacity():
    r = rule("R-H", {"fact": "event.amount", "op": "gte", "value": 100}, decision="HOLD", reason="MULE_ACTIVITY")
    e = Engine()
    n = Night(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                        {"account_id": "A-2", "customer_id": "C-2", "balance": 0}], rules=ruleset(r), cap=2)
    await start(e, n)
    _, b1 = await send(e, n.transfer(100, minutes=10))          # seq 2 HOLD
    assert (b1["decision"], b1["reason_codes"], b1["matched_rules"], b1["balance_after"]) == \
        ("HOLD", ["MULE_ACTIVITY"], ["R-H"], 900)
    _, b2 = await send(e, n.transfer(200, cp="A-2", rail="INTERNAL", minutes=20))  # seq 3 HOLD (internal)
    assert b2["decision"] == "HOLD" and b2["balance_after"] == 700
    _, b3 = await send(e, n.transfer(300, minutes=30))          # seq 4: capacity used -> APPROVE
    assert (b3["decision"], b3["reason_codes"], b3["matched_rules"], b3["balance_after"]) == \
        ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], 400)
    # FRAUD releases seq 2; capacity does NOT come back this hour
    assert await send(e, n.verdict(2, "FRAUD", minutes=31)) == (200, ACK)
    _, b = await send(e, n.transfer(100, minutes=40))
    assert (b["decision"], b["balance_after"]) == ("APPROVE", 400)   # 400 + 100 released - 100
    # LEGIT on internal hold credits receiver
    await send(e, n.verdict(3, "LEGIT", minutes=41))
    assert e.sessions["S-T"].accounts["A-2"].balance == 200
    # repeated verdicts / non-hold verdicts: no money effect
    await send(e, n.verdict(3, "FRAUD", minutes=42))
    await send(e, n.verdict(4, "FRAUD", minutes=43))
    assert e.sessions["S-T"].accounts["A-1"].balance == 400
    # new hour -> capacity again
    _, b = await send(e, n.transfer(100, minutes=61))
    assert b["decision"] == "HOLD"


async def test_capacity_counts_by_event_hour():
    r = rule("R-H", {"all": []}, decision="HOLD", reason="NONE")
    e = Engine()
    n = Night(rules=ruleset(r), cap=1)
    await start(e, n)
    assert (await send(e, n.card(1, minutes=59)))[1]["decision"] == "HOLD"   # 22:59
    assert (await send(e, n.card(1, minutes=60)))[1]["decision"] == "HOLD"   # 23:00 new hour
    assert (await send(e, n.card(1, minutes=61)))[1]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]


async def test_zero_capacity():
    r = rule("R-H", {"all": []}, decision="HOLD", reason="CARD_TESTING")
    e = Engine()
    n = Night(rules=ruleset(r), cap=0)
    await start(e, n)
    _, b = await send(e, n.card(10))
    assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], 99990)


async def test_freeze_and_frozen_account():
    r = rule("R-F", {"fact": "event.amount", "op": "gt", "value": 500}, freeze=True, stop=True)
    e = Engine()
    n = Night(rules=ruleset(r))
    await start(e, n)
    _, b = await send(e, n.transfer(501))
    assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert b["balance_after"] == 100000
    _, b = await send(e, n.transfer(1))
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"]) == ("DECLINE", ["ACCOUNT_FROZEN"], [], [])
    _, b = await send(e, n.salary(50))   # money in still credited
    assert (b["decision"], b["balance_after"]) == ("APPROVE", 100050)


async def test_frozen_checked_before_funds():
    r = rule("R-F", {"all": []}, freeze=True)
    e = Engine()
    n = Night(rules=ruleset(r))
    await start(e, n)
    await send(e, n.card(5))
    _, b = await send(e, n.card(10 ** 9))
    assert b["reason_codes"] == ["ACCOUNT_FROZEN"]


async def test_confirmed_fraud_payee_after_verdict():
    r = rule("R-CF", {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}, reason="MULE_ACTIVITY")
    e = Engine()
    n = Night(rules=ruleset(r))
    await start(e, n)
    _, b = await send(e, n.transfer(100, cp="X-BAD"))
    assert b["decision"] == "APPROVE" and b["facts"] == {"counterparty.confirmed_fraud": False}
    await send(e, n.verdict(2, "FRAUD"))           # verdict on an approved transfer still marks the payee
    _, b = await send(e, n.transfer(100, cp="X-BAD"))
    assert b["decision"] == "DECLINE" and b["facts"] == {"counterparty.confirmed_fraud": True}
    _, b = await send(e, n.card(5))                # not a transfer: fact missing -> null
    assert b["facts"] == {"counterparty.confirmed_fraud": None}


async def test_verdict_on_future_or_unknown_seq_has_no_effect():
    r = rule("R-H", {"all": []}, decision="HOLD", reason="NONE")
    e = Engine()
    n = Night(rules=ruleset(r))
    await start(e, n)
    await send(e, n.verdict(3, "FRAUD"))   # seq 2 refers to future seq 3
    _, b = await send(e, n.transfer(100, cp="X-1"))  # seq 3 HOLD
    assert b["balance_after"] == 99900
    assert e.sessions["S-T"].holds[3].status == "open"
    assert "X-1" not in e.sessions["S-T"].fraud_payees


# ---------------------------------------------------------------------------------- rule engine
async def test_priority_order_stop_and_combination():
    rs = ruleset(
        rule("R-B", {"fact": "event.amount", "op": "gte", "value": 1}, decision="HOLD", reason="MULE_ACTIVITY", priority=5),
        rule("R-A", {"fact": "event.amount", "op": "gte", "value": 1}, decision="APPROVE", reason="NONE", priority=5),
        rule("R-C", {"fact": "event.amount", "op": "gte", "value": 1}, decision="DECLINE", reason="CARD_TESTING",
             priority=7, stop=True),
        rule("R-D", {"fact": "event.amount", "op": "gte", "value": 1}, decision="DECLINE", reason="MULE_ACTIVITY", priority=9),
    )
    e = Engine()
    n = Night(rules=rs)
    await start(e, n)
    _, b = await send(e, n.card(10))
    assert b["matched_rules"] == ["R-A", "R-B", "R-C"]
    assert b["decision"] == "DECLINE"
    assert b["reason_codes"] == ["MULE_ACTIVITY", "CARD_TESTING"]


async def test_default_and_disabled_rules():
    rs = ruleset(rule("R-X", {"fact": "f.out_count_10m", "op": "gte", "value": 0}, enabled=False),
                 rule("R-Y", {"fact": "txn.hour", "op": "eq", "value": 3}), default=("HOLD", "DORMANT_REACTIVATION"))
    e = Engine()
    n = Night(rules=rs)
    await start(e, n)
    _, b = await send(e, n.card(10))
    assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("HOLD", ["DORMANT_REACTIVATION"], [])
    assert b["facts"] == {"txn.hour": 22}   # disabled rule's feature not reported


async def test_unparseable_ruleset_keeps_previous_and_acks():
    r = rule("R-1", {"fact": "event.amount", "op": "gte", "value": 50}, decision="DECLINE")
    e = Engine()
    n = Night(rules=ruleset(r))
    await start(e, n)
    bad = ruleset({"id": "R-Z", "priority": 1, "enabled": True, "text": "Gibberish that means nothing at all."})
    assert await send(e, n.rules_update(bad)) == (200, ACK)
    _, b = await send(e, n.card(60))
    assert b["matched_rules"] == ["R-1"]


async def test_failed_session_start_gives_default():
    bad = ruleset({"id": "R-Z", "priority": 1, "enabled": True, "text": "Nonsense."}, default=("HOLD", "NONE"))
    e = Engine()
    n = Night(rules=bad)
    await start(e, n)
    _, b = await send(e, n.card(60))
    assert (b["decision"], b["matched_rules"], b["facts"]) == ("HOLD", [], {})


async def test_rules_update_feature_sees_earlier_history():
    e = Engine()
    n = Night()
    await start(e, n)
    await send(e, n.login(False, minutes=1))
    await send(e, n.login(False, minutes=2))
    r = rule("R-FL", {"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, decision="HOLD")
    await send(e, n.rules_update(ruleset(r), minutes=3))
    _, b = await send(e, n.transfer(10, minutes=4))
    assert b["decision"] == "HOLD" and b["facts"] == {"f.failed_logins_45m": 2}


# ---------------------------------------------------------------------------------- ordering
async def test_out_of_order_and_duplicates():
    e = Engine()
    n = Night()
    await start(e, n)
    evs = [n.transfer(100), n.transfer(200), n.transfer(300)]
    t3 = asyncio.create_task(send(e, evs[2]))
    t2 = asyncio.create_task(send(e, evs[1]))
    await asyncio.sleep(0.05)
    r1 = await send(e, evs[0])
    r2, r3 = await t2, await t3
    assert [r1[1]["balance_after"], r2[1]["balance_after"], r3[1]["balance_after"]] == [99900, 99700, 99400]
    assert await send(e, evs[1]) == r2               # duplicate -> identical response
    changed = dict(evs[1], amount=999)
    assert await send(e, changed) == (409, {"error": "PAYLOAD_MISMATCH"})
    dup_recv = dict(evs[1], received_at=n.start()["ts"])  # only received_at differs -> duplicate
    n.seq -= 1
    assert await send(e, dup_recv) == r2


async def test_duplicate_while_buffered():
    e = Engine()
    n = Night()
    await start(e, n)
    a, b_ = n.transfer(100), n.transfer(200)
    t1 = asyncio.create_task(send(e, b_))
    t2 = asyncio.create_task(send(e, b_))
    await asyncio.sleep(0.05)
    await send(e, a)
    assert (await t1) == (await t2)


async def test_gap_timeout_gives_up_and_stale():
    e = Engine()
    n = Night(gap_ms=200)
    await start(e, n)
    lost = n.transfer(100)
    nxt = n.transfer(200)
    st, b = await send(e, nxt)            # waits ~200 ms, then seq 2 is given up
    assert b["balance_after"] == 99800
    assert await send(e, lost) == (409, {"error": "STALE_SEQ"})


async def test_consecutive_gaps_given_up_together():
    e = Engine()
    n = Night(gap_ms=300)
    await start(e, n)
    for _ in range(5):
        n.transfer(1)                     # seqs 2..6 lost
    last = n.transfer(10)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    _, b = await send(e, last)
    assert loop.time() - t0 < 1.0
    assert b["balance_after"] == 99990


async def test_after_end_is_stale():
    e = Engine()
    n = Night()
    await start(e, n)
    await send(e, n.end())
    assert await send(e, n.transfer(1)) == (409, {"error": "STALE_SEQ"})


async def test_duplicate_session_start():
    e = Engine()
    n = Night()
    s = n.start()
    r = await send(e, s)
    assert await send(e, s) == r
    other = json.loads(json.dumps(s))
    other["config"]["hold_capacity_per_hour"] = 99
    assert await send(e, other) == (409, {"error": "PAYLOAD_MISMATCH"})


async def test_rush_hour_concurrency_never_overdraws():
    e = Engine()
    n = Night(accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}])
    await start(e, n)
    evs = [n.transfer(1000, minutes=10 + i * 0.01) for i in range(30)]
    shuffled = evs[:]
    random.Random(7).shuffle(shuffled)
    res = await asyncio.gather(*(send(e, ev) for ev in shuffled))
    by_seq = {ev["seq"]: r for ev, r in zip(shuffled, res)}
    decisions = [by_seq[ev["seq"]][1]["decision"] for ev in evs]
    assert decisions == ["APPROVE"] * 10 + ["DECLINE"] * 20
    assert by_seq[evs[9]["seq"]][1]["balance_after"] == 0
    assert all(by_seq[ev["seq"]][1]["reason_codes"] == ["INSUFFICIENT_FUNDS"] for ev in evs[10:])


async def test_sessions_isolated():
    e = Engine()
    a, b = Night("S-A"), Night("S-B")
    await start(e, a)
    await start(e, b)
    await send(e, a.card(500))
    _, r = await send(e, b.card(1))
    assert r["balance_after"] == 99999


async def test_many_nights_in_parallel():
    e = Engine()

    async def night(i):
        n = Night(f"S-{i}", gap_ms=300)
        await start(e, n)
        evs = [n.card(10) for _ in range(20)]
        order = evs[:]
        random.Random(i).shuffle(order)
        await asyncio.gather(*(send(e, ev) for ev in order))
        return e.sessions[f"S-{i}"].accounts["A-1"].balance

    balances = await asyncio.gather(*(night(i) for i in range(40)))
    assert balances == [100000 - 200] * 40
