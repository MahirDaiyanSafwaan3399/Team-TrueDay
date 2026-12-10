# Night Watch: explanation video script (about 5–6 minutes)

Record your screen with the deck PDF in full screen. Read the narration for each slide, and add the live demo where the script marks it.

---

**1. Cover (15 s)**
"This is Night Watch, our real-time fraud rule engine for Byte City Bank. It reads the risk desk's spoken rules and enforces them exactly. It makes no external AI calls, uses no API key, and gives the same answer every time."

**2. The night we defend (25 s)**
"It's 10 PM in Byte City and a fraud crew strikes. Four things make it hard. The rules arrive as spoken English and change mid-night. Money is real, and up to 30 requests can hit the same account at once. Events arrive late, twice, out of order or never. And any fraud we miss comes back later in the night."

**3. Our answer (30 s)**
"Our design rests on one idea. Each night is a single-writer state machine: events are applied strictly in sequence order, one at a time. The response to event k depends only on the state left by events 1 to k−1. That one invariant gives us concurrency safety, correct ordering and a correct ledger. On top of that, everything is deterministic, and a write-ahead log lets us recover from a crash."

**4. Architecture (30 s)**
"A request goes through the HTTP layer and the validator, then reaches its night's session. The sequencer handles duplicates, parks early events and gives up lost ones. The decision pipeline then uses three components: the rule compiler, the feature engine and the ledger. Every applied event is also written to the log."

**5. Request lifecycle (25 s)**
"Every delivery takes exactly one path. Bad JSON, bad fields, an unknown session or an unknown account each get their exact 400 error, and none of them change state. A duplicate gets its stored reply back. A different payload for a seq we already have gets a 409. An event the night has already moved past is stale. Otherwise the event is either next, so we apply it, or early, so we park it."

**6. Out-of-order (30 s)**
"In this example, seq 4 arrives before 3, so we park it. When 3 arrives, we apply 3 and then 4. Seq 5 is lost, so after the 1.5-second gap timeout we give it up and continue with 6. A late copy of 5 gets STALE_SEQ. Lost events in a row are given up together, so the waits don't add up, and a safety valve guarantees we always answer within the 8-second limit."

**7. Decision pipeline (25 s)**
"Every money event goes through seven steps, in the order the specification gives: money in, frozen account, funds, rules, analyst capacity, freeze, then apply and store. The facts field reports every feature that any enabled rule reads, exactly as graded."

**8. Rule compiler (40 s): the core of the pitch**
"Here is the Night 0 rule as the desk speaks it, and next to it our compiled rule, which is identical to the official compilation. We use no language model. Instead we rely on the desk's published conventions. The outcome words are fixed. Numbers are digits. Text values are in quotes. Grouping is always explicit: both/and, either/or, 'it is not the case that'. Compilation has four stages: protect, outcome, structure and leaves."
*(Live demo option: run `python -m pytest tests/test_parser.py -q` and show it pass.)*

**9. Inside the compiler (30 s)**
"Operators come from a closed vocabulary. Features are matched by shape: what is counted, which event types, which key, which window, and whether the current event counts. If the window or key doesn't exist in the keyword table, the fact is undefined and reads as missing, exactly as §1.6 requires. We never guess the nearest feature."

**10. Feature engine (20 s)**
"All 49 features are declared as data and computed by one generic function. A feature added by a rule update still sees the whole night's history, and keys and JSON types are checked strictly."

**11. Ledger (20 s)**
"A HOLD reserves the money. A LEGIT verdict captures it and credits internal receivers. A FRAUD verdict releases it and marks the payee as a fraudster for the rest of the night. Analyst capacity is counted per Dhaka hour, and a freeze is permanent."

**12. Correct under fire (25 s)**
"In our rush-hour test, 30 payments of 1,000 Taka hit an account holding 10,000, all at once and shuffled. Exactly the first ten are approved and the balance ends at zero. Duplicates return identical bytes, nights never share state, and if we kill the process, the night continues after restart."

**13. Evidence (30 s)**
*(Live demo: start the server, then run `python tests/replay.py http://localhost:8080 Night_Watch_Night_0.json` and show ALL PASS.)*
"Night 0 matches exactly, including the out-of-order wave and a full duplicate replay. We have 543 automated tests. Every rule in a 239-case corpus written independently from our code compiles exactly, and on a fresh held-out set we scored 88% before any tuning. The server handles about 6,500 requests per second, and engine time is 17 microseconds per event."

**14. Scoring map (15 s)**
"Each of the nine scored dimensions has a specific mechanism behind it and tests that check it."

**15. Roadmap (20 s)**
"The same invariant scales up. In production we would have one writer per account shard, compute features as streaming aggregates, and send rules through a review-and-canary control plane, so the compiler never sits on the payment path."

**16. Close (10 s)**
"The desk writes the rules. Night Watch enforces them exactly. Thank you."
