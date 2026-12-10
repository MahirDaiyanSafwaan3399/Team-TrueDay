"""Property: shuffled, duplicated delivery gives exactly the answers of in-order delivery."""
import asyncio
import json
import random

from nightwatch.engine import Engine
from helpers import Night, ruleset

RULES = ruleset(
    {"id": "R-1", "priority": 10, "enabled": True,
     "text": "If the number of card payments with the same card in the 10 minutes before this one is at least 3, decline it as card testing, freeze the account, and don't check any further rules."},
    {"id": "R-2", "priority": 20, "enabled": True,
     "text": "Hold it for the analysts as mule activity when the amount is at least 3000, and keep checking the rest."},
    {"id": "R-3", "priority": 30, "enabled": True,
     "text": "If the customer failed to log in 2 or more times in the 30 minutes before this event, and it's a transfer to a payee they have never paid before, decline it as an account takeover and keep checking the rest."},
)


def make_night(sid, rng):
    n = Night(sid, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 20000},
                             {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}], rules=RULES, cap=2)
    evs = [n.start()]
    t = 1.0
    for _ in range(45):
        t += rng.choice([0.5, 1, 2, 5])
        r = rng.random()
        if r < 0.3:
            evs.append(n.card(rng.randint(10, 4000), card=rng.choice(["K-1", "K-2"]), minutes=t))
        elif r < 0.5:
            evs.append(n.transfer(rng.randint(100, 5000), cp=rng.choice(["X-1", "X-2", "A-2"]),
                                  rail=rng.choice(["NPSB", "INTERNAL"]), minutes=t))
        elif r < 0.6:
            evs.append(n.login(rng.random() < 0.4, minutes=t))
        elif r < 0.7:
            evs.append(n.salary(rng.randint(100, 3000), minutes=t))
        elif r < 0.8 and n.seq > 3:
            evs.append(n.verdict(rng.randint(2, n.seq), rng.choice(["FRAUD", "LEGIT"]), minutes=t))
        elif r < 0.9:
            evs.append(n.cashout(rng.randint(100, 3000), minutes=t))
        else:
            evs.append(n.transfer(rng.randint(100, 2000), acct="A-2", cust="C-2", cp="A-1", rail="INTERNAL", minutes=t))
    for ev in evs:   # INTERNAL transfers must target another account
        if ev.get("rail") == "INTERNAL" and ev["counterparty"]["account_id"] in (ev["account_id"], "X-1", "X-2"):
            ev["counterparty"]["account_id"] = "A-2" if ev["account_id"] == "A-1" else "A-1"
    evs.append(n.end(minutes=t + 1))
    return evs


async def run_ordered(evs):
    e = Engine()
    out = {}
    for ev in evs:
        out[ev["seq"]] = await e.handle(json.dumps(ev).encode())
    return out


async def run_chaos(evs, rng):
    e = Engine()
    out = {}
    await e.handle(json.dumps(evs[0]).encode())
    out[1] = (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})
    rest = evs[1:]
    i = 0
    while i < len(rest):
        wave = rest[i:i + rng.randint(1, 12)]
        sends = wave + rng.sample(wave, k=min(len(wave), rng.randint(0, 3)))
        rng.shuffle(sends)

        async def one(k, ev):
            await asyncio.sleep(0.002 * k)
            return ev, await e.handle(json.dumps(ev).encode())

        for ev, res in await asyncio.gather(*(one(k, ev) for k, ev in enumerate(sends))):
            if ev["seq"] in out and ev["seq"] in {w["seq"] for w in wave} and out[ev["seq"]] != res:
                raise AssertionError(f"duplicate of seq {ev['seq']} answered differently")
            out[ev["seq"]] = res
        i += len(wave)
    return out


async def test_chaos_equals_order():
    for seed in range(25):
        rng = random.Random(seed)
        evs = make_night(f"P-{seed}", rng)
        ordered = await run_ordered(evs)
        chaos = await run_chaos(evs, random.Random(seed + 1000))
        assert ordered == chaos, f"seed {seed}"
        assert all(st == 200 for st, _ in ordered.values()), [r for r in ordered.values() if r[0] != 200][:2]
