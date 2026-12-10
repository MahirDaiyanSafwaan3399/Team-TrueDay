"""Keyword table features, built-in facts and operator semantics (Rule Language §1.4-§2)."""
from nightwatch.evaluator import eval_cond, eval_leaf
from nightwatch.keywords import MISSING, FEATURES, FactContext, Rec
from nightwatch.timeutil import parse_ts
from helpers import Night


def ctx_for(events, balance=1000, fraud=()):
    recs = [Rec(e["seq"], e["type"], parse_ts(e["ts"]), e) for e in events]
    return FactContext(recs[-1], recs[:-1], balance, set(fraud))


def test_feature_table_complete():
    expected = {"f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_max_120m",
                "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m",
                "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
                "f.devices_60m", "f.failed_25m", "f.last_memo", "f.last_out_memo", "f.last_reset_method",
                "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
                "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_new_sum_90m",
                "f.out_sum_30m_inc", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m",
                "f.tr_max_60m"}
    expected |= {f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)}
    expected |= {f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)}
    expected |= {f"f.out_sum_{n}m" for n in (15, 30, 60, 90)}
    assert set(FEATURES) == expected


def test_out_count_window_edges():
    n = Night()
    evs = [n.start(), n.card(1, minutes=0), n.bill(1, minutes=5), n.cashout(1, minutes=9.99),
           n.transfer(1, minutes=10)]
    c = ctx_for(evs)
    # window [t-10, t] includes the card payment at exactly t-10
    assert c.get("f.out_count_10m") == 3
    assert c.get("f.out_sum_30m_inc") == 4
    assert c.get("f.out_sum_30m") == 3
    assert c.get("f.out_cnt_60m") == 3
    assert c.get("f.mins_since_out") == 0   # 0.01 min ago -> floor 0


def test_key_must_match_and_other_accounts_ignored():
    n = Night()
    evs = [n.start(), n.card(5, acct="A-2", cust="C-2", card="K-2"), n.card(7, card="K-1"), n.card(3, card="K-1")]
    c = ctx_for(evs)
    assert c.get("f.card_count_10m") == 1
    assert c.get("f.card_max_30m") == 7
    assert c.get("f.card_max_120m") == 7       # current (3) included but smaller
    assert c.get("f.out_count_10m") == 1
    assert c.get("f.cashouts_10m") == 0
    assert c.get("f.cash_max_45m") is MISSING


def test_card_features():
    n = Night()
    evs = [n.start(), n.card(50, minutes=1), n.card(100, minutes=2), n.card(101, minutes=3), n.card(500, minutes=4)]
    c = ctx_for(evs)
    assert c.get("f.small_card_10m") == 2
    assert c.get("f.card_cnt_5m") == 3
    assert c.get("f.card_txn_15m") == 3
    assert c.get("f.card_30m") == 3
    assert c.get("f.card_max_120m") == 500
    assert c.get("f.card_max_30m") == 101


def test_cashout_and_agents():
    n = Night()
    evs = [n.start(), n.cashout(10, agent="AG-1", minutes=1), n.cashout(20, agent="AG-2", minutes=2),
           n.cashout(30, agent="AG-1", minutes=3), n.cashout(5, agent="AG-3", minutes=4)]
    c = ctx_for(evs)
    assert c.get("f.agents_90m") == 3          # AG-1, AG-2 + current AG-3
    assert c.get("f.cashouts_10m") == 3
    assert c.get("f.cash_count_60m") == 3
    assert c.get("f.cash_max_45m") == 30


def test_payee_distinct_senders():
    n = Night(accounts=[{"account_id": a, "customer_id": c, "balance": 1000} for a, c in
                        (("A-1", "C-1"), ("A-2", "C-2"), ("A-3", "C-3"))])
    evs = [n.start(), n.transfer(1, cp="X-M", acct="A-2", cust="C-2", minutes=1),
           n.transfer(1, cp="X-M", acct="A-3", cust="C-3", minutes=2),
           n.transfer(1, cp="X-M", acct="A-2", cust="C-2", minutes=3),
           n.transfer(1, cp="X-O", acct="A-1", minutes=4),
           n.transfer(1, cp="X-M", acct="A-1", minutes=20)]
    c = ctx_for(evs)
    assert c.get("f.payers_60m") == 2
    assert c.get("f.senders_to_cp_60m") == 3
    assert c.get("f.senders_15m") == 1          # only current within 15 min
    assert c.get("f.cp_senders_30m") == 3


def test_login_device_features():
    n = Night()
    evs = [n.start(), n.login(False, device="D-9", cust="C-7", minutes=1), n.login(False, device="D-1", minutes=2),
           n.login(True, device="D-2", minutes=3), n.login(False, device="D-1", minutes=4),
           n.transfer(20000, device="D-1", minutes=5), n.transfer(9999, device="D-1", minutes=6),
           n.transfer(10, device="D-1", minutes=30)]
    c = ctx_for(evs)
    assert c.get("f.dev_fail_30m") == 2
    assert c.get("f.dev_people_60m") == 1       # C-1 only (C-7 logged in on D-9)
    assert c.get("f.devices_60m") == 2           # D-1, D-2
    assert c.get("f.failed_25m") == 0            # window [5, 30]: failures at minutes 2 and 4 are outside
    assert c.get("f.failed_logins_30m") == 2
    assert c.get("f.mins_since_fail") == 26
    assert c.get("f.mins_since_login") == 27
    assert c.get("f.dev_big_60m") == 1
    assert c.get("f.cust_amt_60m") == 20000 + 9999


def test_cust_events_and_latest_values():
    n = Night()
    evs = [n.start(), n.sim_swap(minutes=1), n.device_change(new="D-NEW", minutes=2), n.reset("CALL_CENTER", minutes=3),
           n.transfer(5, memo="invest bonus", minutes=4), n.cashout(5, memo="cash", minutes=5),
           n.transfer(5, minutes=6), n.ben_add("X-77", minutes=7),
           n.transfer(70, cp="X-77", first_seen="2026-12-01", minutes=17.5)]
    c = ctx_for(evs)
    assert c.get("f.mins_since_sim_swap") == 16
    assert c.get("f.mins_since_device_change") == 15
    assert c.get("f.mins_since_reset") == 14
    assert c.get("f.new_device") == "D-NEW"
    assert c.get("f.last_reset_method") == "CALL_CENTER"
    assert c.get("f.last_memo") is MISSING        # latest earlier transfer (minute 6) has no memo
    assert c.get("f.last_out_memo") is MISSING
    assert c.get("counterparty.mins_since_beneficiary_add") == 10
    assert c.get("counterparty.first_seen_days") == 9
    assert c.get("counterparty.is_new") is False
    assert c.get("f.tr_max_60m") == 5
    assert c.get("f.out_new_sum_90m") == 10       # earlier transfers had first_seen null


def test_builtins():
    n = Night()
    evs = [n.start(), n.transfer(45000, geo="Rajshahi", minutes=125)]
    c = ctx_for(evs, balance=777, fraud={"X-9"})
    assert c.get("account.balance") == 777
    assert c.get("txn.hour") == 0                 # 22:00 + 125 min = 00:05 Dhaka
    assert c.get("txn.geo_is_home") is True
    assert c.get("txn.amount_pct_of_monthly_avg") == 150
    assert c.get("counterparty.confirmed_fraud") is True
    assert c.get("counterparty.is_new") is True
    assert c.get("counterparty.first_seen_days") is MISSING
    assert c.get("event.counterparty.first_seen") is MISSING
    assert c.get("f.mins_since_sim_swap") is MISSING
    assert c.get("risk.score") is MISSING
    assert c.get("event.seq") is MISSING          # not in the keyword table
    card = ctx_for([n.card(10)])
    assert card.get("txn.geo_is_home") is MISSING
    assert card.get("counterparty.is_new") is MISSING
    assert card.get("f.payers_60m") is MISSING     # no payee key on a card payment


def test_pct_zero_avg():
    n = Night()
    ev = n.transfer(300, avg_monthly_out=0)
    assert ctx_for([ev]).get("txn.amount_pct_of_monthly_avg") == 30000


def test_operator_semantics():
    assert eval_leaf(MISSING, "neq", 5) is False
    assert eval_leaf(MISSING, "not_in", [1]) is False
    assert eval_leaf(None, "is_missing", None) is True
    assert eval_leaf(True, "eq", 1) is False
    assert eval_leaf(1, "eq", True) is False
    assert eval_leaf(True, "neq", 1) is False      # type mismatch -> false
    assert eval_leaf(5, "gt", True) is False
    assert eval_leaf("7000", "gte", 10) is False
    assert eval_leaf(7000, "eq", "7000") is False
    assert eval_leaf(10, "in", [10.5, "10", 10]) is True
    assert eval_leaf(10, "not_in", ["10"]) is True
    assert eval_leaf(10, "in", []) is False
    assert eval_leaf(10, "not_in", []) is True
    assert eval_leaf("Invest BONUS now", "contains_any", ["bonus"]) is True
    assert eval_leaf("anything", "contains_any", [""]) is True
    assert eval_leaf("x", "contains_any", []) is False
    assert eval_leaf(5, "contains_any", ["5"]) is False
    assert eval_leaf("Café", "contains_any", ["CAFÉ"]) is True   # NFC normalisation
    assert eval_leaf("টাকা দিন", "contains_any", ["টাকা"]) is True
    assert eval_leaf(2 ** 40, "gt", 2 ** 39) is True
    assert eval_leaf("Cash", "eq", "cash") is False


def test_condition_forms():
    get = {"a": 1, "b": MISSING}.get
    assert eval_cond({"all": []}, get) is True
    assert eval_cond({"any": []}, get) is False
    assert eval_cond({"not": {"fact": "b", "op": "neq", "value": 1}}, get) is True
    assert eval_cond({"any": [{"fact": "a", "op": "eq", "value": 2}, {"fact": "a", "op": "lte", "value": 1}]}, get)
