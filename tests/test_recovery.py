"""Crash recovery: a restarted process rebuilds every live night from the write-ahead log."""
import json

from nightwatch.engine import Engine
from helpers import Night, rule, ruleset


async def send(e, ev):
    return await e.handle(json.dumps(ev).encode())


async def test_restart_rebuilds_state(tmp_path):
    wal = str(tmp_path / "wal.jsonl")
    r = rule("R-H", {"fact": "event.amount", "op": "gte", "value": 500}, decision="HOLD", reason="MULE_ACTIVITY")
    e1 = Engine(wal)
    e1.open_wal()
    n = Night("S-REC", rules=ruleset(r), gap_ms=200)
    done = Night("S-DONE")
    await send(e1, done.start())
    await send(e1, done.end())
    await send(e1, n.start())
    first = await send(e1, n.transfer(600))           # seq 2 HOLD
    await send(e1, n.card(100))                       # seq 3
    n.card(1)                                         # seq 4 lost
    await send(e1, n.card(50))                        # seq 5 -> seq 4 given up
    e1._wal.close()

    e2 = Engine(wal)
    e2.open_wal()
    assert "S-DONE" not in e2.sessions                # finished nights dropped
    s = e2.sessions["S-REC"]
    assert s.accounts["A-1"].balance == 100000 - 600 - 100 - 50
    assert 4 in s.given_up and s.next_seq == 6
    # duplicates after restart return the original answer
    n2 = Night("S-REC", rules=ruleset(r))
    n2.start()
    assert await send(e2, n2.transfer(600)) == first
    # the night continues normally
    await send(e2, n.verdict(2, "FRAUD"))
    assert s.accounts["A-1"].balance == 100000 - 100 - 50
    with open(wal, encoding="utf-8") as fh:
        assert all(json.loads(line)["s"] == "S-REC" for line in fh)
