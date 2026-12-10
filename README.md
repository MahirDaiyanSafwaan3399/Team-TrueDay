# Night Watch

A deterministic, real-time fraud rule engine for Byte City Bank, built for the Byte City AI Hackathon at RUET CSE Fest 2K27 (Mission 01).

Night Watch serves `GET /health` and `POST /decide`. For every event of a simulated banking night it:

1. puts the event in its place in the night's order;
2. keeps the night's state: balances, holds, freezes and history;
3. compiles the risk desk's spoken English rules into exact rules and evaluates them;
4. returns the one correct response, synchronously.

The service makes no external AI or API calls and needs no API key. The English rules are compiled by a deterministic parser built on the desk's published conventions (Rule Language §1.7).

## Run

```bash
pip install -r requirements.txt
python -m nightwatch.server          # listens on $PORT (default 8080)
```

Docker:

```bash
docker build -t nightwatch .
docker run -p 8080:8080 -v nightwatch-data:/data nightwatch
```

| Env var | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | HTTP port |
| `NW_WAL` | `data/wal.jsonl` | Write-ahead log path for crash recovery (empty string disables it) |
| `LOG_LEVEL` | `INFO` | Python log level |

**Run exactly one process.** All of a night's state lives in that process, which is the single writer for the night. Do not start the server with several workers.

## Test

```bash
pip install -r requirements-dev.txt
python -m pytest -q                                          # 543 tests (+3 known-limit xfails)
python tests/replay.py http://localhost:8080 Night_Watch_Night_0.json
PYTHONPATH=. python tests/loadtest.py http://localhost:8080 200 60
```

## Layout

| File | What it does |
|---|---|
| `nightwatch/server.py` | aiohttp HTTP layer |
| `nightwatch/validation.py` | Per-type request schema and 400 error codes (§7, §8.4) |
| `nightwatch/engine.py` | Sessions, sequencer (ordering, duplicates, gap timeout), ledger, 7-step pipeline, verdicts, WAL |
| `nightwatch/rule_parser.py` | Compiles English rule text into exact JSON rules, deterministically |
| `nightwatch/evaluator.py` | Condition semantics (§1.3–1.4), rule ordering, stop, default, `facts` |
| `nightwatch/keywords.py` | The keyword table: event fields, built-in facts, all 49 features as data |
| `nightwatch/timeutil.py` | Timestamp parsing and the Dhaka clock |

## Key decisions

- **One writer per night.** Events are applied strictly in `seq` order, and no `await` happens while state is changing. A rush of concurrent requests on one account is therefore serialized, and an account can never be overdrawn.
- **Ordering.** An early `seq` is parked on a future. A missing `seq` is given up `gap_timeout_ms` after the night became blocked on it, and consecutive missing seqs are given up together. A late copy of a given-up seq gets `409 STALE_SEQ`. As a safety valve, no request waits longer than 6.5 s.
- **Idempotency.** The stored response per `seq` is replayed for duplicates. Payload identity is the canonical JSON without `received_at`, and a different payload gets `409 PAYLOAD_MISMATCH`.
- **`facts`.** It reports every built-in fact and feature read by any enabled rule, not only the rules that were evaluated, with `null` for missing values. It never echoes `event.*` fields.
- **Several rules match.** The most severe decision wins (DECLINE › HOLD › APPROVE). `reason_codes` lists the matched rules' reasons in evaluation order, de-duplicated, with `NONE` only when nothing else applies.
- **Ruleset that cannot be compiled.** The event is answered with `ACK`, which is always the expected answer. A failed `SESSION_START` leaves the night with the ruleset's default; a failed `RULES_UPDATE` keeps the previous rules (§1.8). If only one rule cannot be compiled, the rest of the ruleset still applies.
- **Crash recovery.** Every applied event and every give-up is appended to a JSONL write-ahead log. On restart, live nights are rebuilt by replaying the log through the same deterministic code, and the log is compacted.

## Deploy

Use any always-on host that runs one container with a persistent volume at `/data`, for example a VPS, Fly.io or Railway. Avoid free tiers that sleep the service: it must stay up for the whole 48-hour evaluation.
