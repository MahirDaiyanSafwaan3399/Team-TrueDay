"""Replay a Night file (Night_Watch_Night_0.json format) against a running service.

Sends deliveries in file order; consecutive deliveries in the same out-of-order wave block
are sent concurrently (staggered) exactly like the grader. Every response is compared
field by field with the expected status and body.

    python tests/replay.py http://localhost:8080 Night_Watch_Night_0.json
"""
from __future__ import annotations

import asyncio
import json
import sys

import aiohttp

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts")


def compare(exp_status, exp_body, status, body) -> list[str]:
    errs = []
    if status != exp_status:
        errs.append(f"status {status} != {exp_status}")
    if "error" in exp_body or "error" in (body or {}):
        if (body or {}).get("error") != exp_body.get("error"):
            errs.append(f"error {body} != {exp_body}")
        return errs
    for f in GRADED:
        if f == "facts":
            for k, v in (exp_body.get("facts") or {}).items():
                got = (body.get("facts") or {}).get(k, "<absent>")
                if got != v or type(got) is not type(v):
                    errs.append(f"facts.{k}: {got!r} != {v!r}")
            continue
        if f == "balance_after" and exp_body.get(f) is None:
            continue
        if body.get(f) != exp_body.get(f):
            errs.append(f"{f}: {body.get(f)!r} != {exp_body.get(f)!r}")
    return errs


async def send(session, url, delivery):
    payload = delivery.get("raw")
    data = payload if payload is not None else json.dumps(delivery["event"])
    async with session.post(url + "/decide", data=data, headers={"Content-Type": "application/json"}) as r:
        text = await r.text()
        try:
            body = json.loads(text)
        except ValueError:
            body = {"_raw": text}
        return r.status, body


async def run(url: str, night: dict, verbose=True) -> int:
    deliveries = night["deliveries"]
    failures = 0
    async with aiohttp.ClientSession() as session:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            group = [d]
            if d.get("wave") not in (None, "seq"):
                j = i + 1
                while j < len(deliveries) and deliveries[j].get("wave") == d.get("wave") \
                        and deliveries[j].get("block") == d.get("block"):
                    group.append(deliveries[j])
                    j += 1
                waves = [w for w in night.get("waves", []) if w.get("kind") == d.get("wave")]
                blk = d.get("block", 0)
                if blk is not None and blk < len(waves) and waves[blk].get("order"):
                    order = waves[blk]["order"]
                    group.sort(key=lambda x: order.index(x["event"]["seq"]) if x["event"]["seq"] in order else 99)

            async def one(k, dl):
                await asyncio.sleep(0.03 * k)
                return dl, await send(session, url, dl)

            results = await asyncio.gather(*(one(k, dl) for k, dl in enumerate(group)))
            for dl, (status, body) in results:
                errs = compare(dl["status"], dl["body"], status, body)
                seq = dl["event"].get("seq") if isinstance(dl.get("event"), dict) else "?"
                if errs:
                    failures += 1
                    print(f"  FAIL seq={seq}: " + "; ".join(errs))
                elif verbose:
                    print(f"  ok   seq={seq} {body.get('decision') or body.get('error')}")
            i += len(group)
    return failures


def main():
    url, path = sys.argv[1].rstrip("/"), sys.argv[2]
    with open(path, encoding="utf-8") as fh:
        night = json.load(fh)
    nights = night if isinstance(night, list) else [night]
    total = 0
    for n in nights:
        print(f"night {n.get('night')}")
        total += asyncio.run(run(url, n))
    print("ALL PASS" if total == 0 else f"{total} FAILURES")
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    main()
