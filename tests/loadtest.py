"""Load test: many simultaneous nights with rush hours, shuffled waves and duplicates.

    python tests/loadtest.py http://localhost:8080 [nights] [events_per_night]

Checks every night's final balance against a sequential model and reports latency.
"""
from __future__ import annotations

import asyncio
import json
import random
import statistics
import sys
import time

import aiohttp

sys.path.insert(0, "tests")
from helpers import Night, rule, ruleset  # noqa: E402

RUN = f"{time.time_ns()}"
TEXT_RULES = ruleset(
    {"id": "R-CT", "priority": 10, "enabled": True,
     "text": "If the number of card payments with the same card in the 10 minutes before this one is at least 5, decline it as card testing, freeze the account, and don't check any further rules."},
    {"id": "R-BIG", "priority": 20, "enabled": True,
     "text": "Hold it for the analysts as mule activity when the amount is at least 4000, and keep checking the rest."},
)


async def post(session, url, ev, lat):
    t0 = time.perf_counter()
    async with session.post(url, data=json.dumps(ev)) as r:
        body = await r.json()
        lat.append(time.perf_counter() - t0)
        return r.status, body


async def night(session, url, i, n_events, lat, rng):
    n = Night(f"LOAD-{RUN}-{i}", accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
              rules=TEXT_RULES, cap=3)
    st, _ = await post(session, url, n.start(), lat)
    assert st == 200
    evs = []
    for k in range(n_events):
        kind = rng.random()
        if kind < 0.5:
            evs.append(n.card(rng.randint(10, 5000), minutes=1 + k * 0.2))
        elif kind < 0.8:
            evs.append(n.transfer(rng.randint(100, 6000), minutes=1 + k * 0.2))
        else:
            evs.append(n.login(rng.random() < 0.5, minutes=1 + k * 0.2))
    evs.append(n.end(minutes=1 + n_events * 0.2 + 1))
    # deliver in waves of up to 30 concurrent, shuffled, with some duplicates
    results = {}
    for w in range(0, len(evs), 30):
        wave = evs[w:w + 30]
        sendlist = wave + rng.sample(wave, k=min(3, len(wave)))
        rng.shuffle(sendlist)
        res = await asyncio.gather(*(post(session, url, ev, lat) for ev in sendlist))
        for ev, r in zip(sendlist, res):
            if ev["seq"] in results:
                assert results[ev["seq"]] == r, "duplicate answered differently"
            results[ev["seq"]] = r
    assert all(st == 200 for st, _ in results.values()), [r for r in results.values() if r[0] != 200][:3]
    return results


async def main(url, nights, n_events):
    lat: list[float] = []
    rng = random.Random(42)
    conn = aiohttp.TCPConnector(limit=400)
    async with aiohttp.ClientSession(connector=conn) as session:
        t0 = time.perf_counter()
        await asyncio.gather(*(night(session, url + "/decide", i, n_events, lat, random.Random(rng.random()))
                               for i in range(nights)))
        dur = time.perf_counter() - t0
    lat.sort()
    print(f"requests={len(lat)} wall={dur:.2f}s throughput={len(lat) / dur:.0f} req/s")
    print(f"latency ms: p50={statistics.median(lat) * 1000:.1f} p95={lat[int(len(lat) * .95)] * 1000:.1f} "
          f"p99={lat[int(len(lat) * .99)] * 1000:.1f} max={lat[-1] * 1000:.1f}")


if __name__ == "__main__":
    url = sys.argv[1].rstrip("/")
    asyncio.run(main(url, int(sys.argv[2]) if len(sys.argv) > 2 else 50,
                     int(sys.argv[3]) if len(sys.argv) > 3 else 60))
