"""The keyword table (Rule Language §2): event fields, built-in facts and features.

Features are declared as data and computed by one generic function, so every
definition follows the same rules (§1.6): history = processed valid events in seq
order; key must match the current event's value (strict JSON type); window [t-W, t];
"since"/"latest" look at the latest earlier matching event.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .timeutil import dhaka_date, dhaka_hour, parse_date


class _Missing:
    __slots__ = ()

    def __repr__(self):
        return "MISSING"


MISSING = _Missing()

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def jtype(v) -> str:
    """JSON type name, with booleans distinct from numbers."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "obj"
    return "other"


def same(a, b) -> bool:
    return jtype(a) == jtype(b) and a == b


def get_path(obj, path: str):
    """Dotted-path lookup; returns None when absent."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


# ---------------------------------------------------------------------------------------------
# Event fields (only these event.* keywords are defined; anything else is missing)
# ---------------------------------------------------------------------------------------------
EVENT_FIELDS = frozenset("event." + p for p in [
    "type", "amount", "account_id",
    "customer.id", "customer.segment", "customer.age_band", "customer.account_age_days",
    "customer.last_active_days", "customer.avg_monthly_out", "customer.home_geo",
    "geo", "device_id", "rail", "memo",
    "counterparty.account_id", "counterparty.bank", "counterparty.name", "counterparty.first_seen",
    "agent_id", "card_id", "merchant.id", "merchant.category", "merchant.country", "entry_mode",
    "biller_category", "source", "source_country", "success", "old_device_id", "new_device_id",
    "method", "beneficiary.account_id", "beneficiary.bank", "beneficiary.name",
    "ref_seq", "verdict",
])

BUILTINS = frozenset([
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
])


# ---------------------------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Feature:
    types: frozenset
    key: str                      # path shared with the current event
    agg: str                      # count | sum | max | distinct | latest | since
    window: int | None = None     # minutes; None for latest/since
    include_current: bool = False
    value: str | None = None      # path aggregated (sum/max: amount, distinct/latest: field)
    pred: Callable | None = None  # extra filter on a candidate event
    consts: tuple = field(default=())  # numbers baked into the definition (compiler checks)


def _amount_gte(n):
    return lambda ev: isinstance(ev.get("amount"), int) and not isinstance(ev.get("amount"), bool) and ev["amount"] >= n


def _amount_lte(n):
    return lambda ev: isinstance(ev.get("amount"), int) and not isinstance(ev.get("amount"), bool) and ev["amount"] <= n


def _success_is(b):
    return lambda ev: ev.get("success") is b


def _first_seen_missing(ev):
    return get_path(ev, "counterparty.first_seen") is None


T = frozenset
FEATURES: dict[str, Feature] = {
    "f.agents_90m": Feature(T({"MFS_CASHOUT"}), "account_id", "distinct", 90, True, "agent_id"),
    "f.bills_20m": Feature(T({"BILL_PAY"}), "account_id", "count", 20),
    "f.card_30m": Feature(T({"CARD_TXN"}), "card_id", "count", 30),
    "f.card_cnt_5m": Feature(T({"CARD_TXN"}), "card_id", "count", 5),
    "f.card_count_10m": Feature(T({"CARD_TXN"}), "card_id", "count", 10),
    "f.card_max_120m": Feature(T({"CARD_TXN"}), "card_id", "max", 120, True, "amount"),
    "f.card_max_30m": Feature(T({"CARD_TXN"}), "card_id", "max", 30, False, "amount"),
    "f.card_txn_15m": Feature(T({"CARD_TXN"}), "card_id", "count", 15),
    "f.cash_count_60m": Feature(T({"MFS_CASHOUT"}), "customer.id", "count", 60),
    "f.cash_max_45m": Feature(T({"MFS_CASHOUT"}), "account_id", "max", 45, False, "amount"),
    "f.cashouts_10m": Feature(T({"MFS_CASHOUT"}), "account_id", "count", 10),
    "f.cp_senders_30m": Feature(T({"TRANSFER"}), "counterparty.account_id", "distinct", 30, True, "account_id"),
    "f.cust_amt_60m": Feature(T({"TRANSFER", "LOGIN"}), "customer.id", "sum", 60, False, "amount"),
    "f.dev_big_60m": Feature(T({"TRANSFER", "MFS_CASHOUT"}), "device_id", "count", 60,
                             pred=_amount_gte(10000), consts=(10000,)),
    "f.dev_fail_30m": Feature(T({"LOGIN"}), "device_id", "count", 30, pred=_success_is(False)),
    "f.dev_people_60m": Feature(T({"LOGIN", "TRANSFER"}), "device_id", "distinct", 60, False, "customer.id"),
    "f.devices_60m": Feature(T({"LOGIN"}), "customer.id", "distinct", 60, False, "device_id"),
    "f.failed_25m": Feature(T({"LOGIN"}), "customer.id", "count", 25, pred=_success_is(False)),
    "f.last_memo": Feature(T({"TRANSFER"}), "account_id", "latest", value="memo"),
    "f.last_out_memo": Feature(T({"TRANSFER", "MFS_CASHOUT"}), "account_id", "latest", value="memo"),
    "f.last_reset_method": Feature(T({"PASSWORD_RESET"}), "customer.id", "latest", value="method"),
    "f.mins_since_device_change": Feature(T({"DEVICE_CHANGE"}), "customer.id", "since"),
    "f.mins_since_fail": Feature(T({"LOGIN"}), "customer.id", "since", pred=_success_is(False)),
    "f.mins_since_login": Feature(T({"LOGIN"}), "customer.id", "since", pred=_success_is(True)),
    "f.mins_since_out": Feature(OUT4, "account_id", "since"),
    "f.mins_since_reset": Feature(T({"PASSWORD_RESET"}), "customer.id", "since"),
    "f.mins_since_sim_swap": Feature(T({"SIM_SWAP"}), "customer.id", "since"),
    "f.new_device": Feature(T({"DEVICE_CHANGE"}), "customer.id", "latest", value="new_device_id"),
    "f.out_cnt_60m": Feature(OUT4, "account_id", "count", 60),
    "f.out_new_sum_90m": Feature(T({"TRANSFER"}), "account_id", "sum", 90, False, "amount",
                                 pred=_first_seen_missing),
    "f.out_sum_30m_inc": Feature(OUT4, "account_id", "sum", 30, True, "amount"),
    "f.payers_60m": Feature(T({"TRANSFER"}), "counterparty.account_id", "distinct", 60, False, "account_id"),
    "f.senders_15m": Feature(T({"TRANSFER"}), "counterparty.account_id", "distinct", 15, True, "account_id"),
    "f.senders_to_cp_60m": Feature(T({"TRANSFER"}), "counterparty.account_id", "distinct", 60, True, "account_id"),
    "f.small_card_10m": Feature(T({"CARD_TXN"}), "card_id", "count", 10,
                                pred=_amount_lte(100), consts=(100,)),
    "f.tr_max_60m": Feature(T({"TRANSFER"}), "account_id", "max", 60, False, "amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = Feature(T({"LOGIN"}), "customer.id", "count", _n,
                                                 pred=_success_is(False))
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = Feature(OUT4, "account_id", "count", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = Feature(OUT4, "account_id", "sum", _n, False, "amount")

# Every keyword a rule may name. Names outside this set always read as missing.
GRADED_FACTS = BUILTINS | frozenset(FEATURES)
ALL_KEYWORDS = EVENT_FIELDS | GRADED_FACTS


@dataclass
class Rec:
    """One processed event in the night's history."""
    seq: int
    type: str
    t: int        # epoch seconds of ts
    ev: dict


def compute_feature(feat: Feature, cur: Rec, history: list[Rec]):
    kv = get_path(cur.ev, feat.key)
    if kv is None:
        return MISSING

    def matches(r: Rec) -> bool:
        if r.type not in feat.types:
            return False
        if not same(get_path(r.ev, feat.key), kv):
            return False
        return feat.pred is None or feat.pred(r.ev)

    if feat.agg in ("latest", "since"):
        for r in reversed(history):
            if matches(r):
                if feat.agg == "since":
                    return (cur.t - r.t) // 60
                v = get_path(r.ev, feat.value)
                return MISSING if v is None else v
        return MISSING

    lo = cur.t - feat.window * 60
    cands = [r for r in history if lo <= r.t <= cur.t and matches(r)]
    if feat.include_current and matches(cur):
        cands.append(cur)

    if feat.agg == "count":
        return len(cands)
    if feat.agg == "distinct":
        vals = {(jtype(v), v) for v in (get_path(r.ev, feat.value) for r in cands)
                if v is not None and not isinstance(v, (list, dict))}
        return len(vals)
    amounts = [r.ev.get("amount") for r in cands]
    amounts = [a for a in amounts if isinstance(a, int) and not isinstance(a, bool)]
    if feat.agg == "sum":
        return sum(amounts)
    if feat.agg == "max":
        return max(amounts) if amounts else MISSING
    raise ValueError(feat.agg)


class FactContext:
    """Lazily computes and memoizes facts for one money-out event at the rule engine."""

    def __init__(self, cur: Rec, history: list[Rec], balance: int, fraud_payees: set):
        self.cur = cur
        self.ev = cur.ev
        self.history = history
        self.balance = balance
        self.fraud_payees = fraud_payees
        self._memo: dict[str, object] = {}

    def get(self, name: str):
        if name in self._memo:
            return self._memo[name]
        v = self._compute(name)
        if v is None:
            v = MISSING
        self._memo[name] = v
        return v

    def _compute(self, name: str):
        ev = self.ev
        if name in EVENT_FIELDS:
            v = get_path(ev, name[len("event."):])
            return MISSING if v is None else v
        if name in FEATURES:
            return compute_feature(FEATURES[name], self.cur, self.history)
        if name not in BUILTINS:
            return MISSING
        is_transfer = ev.get("type") == "TRANSFER"
        if name == "account.balance":
            return self.balance
        if name == "txn.hour":
            return dhaka_hour(self.cur.t)
        if name == "txn.geo_is_home":
            geo, home = ev.get("geo"), get_path(ev, "customer.home_geo")
            if geo is None or home is None:
                return MISSING
            return geo == home
        if name == "txn.amount_pct_of_monthly_avg":
            avg = get_path(ev, "customer.avg_monthly_out")
            amt = ev.get("amount")
            if jtype(avg) != "int" or jtype(amt) != "int":
                return MISSING
            return (amt * 100) // max(1, avg)
        if not is_transfer:
            return MISSING
        cp = ev.get("counterparty") or {}
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            d = parse_date(cp.get("first_seen"))
            if d is None:
                return MISSING
            return (dhaka_date(self.cur.t) - d).days
        if name == "counterparty.confirmed_fraud":
            return cp.get("account_id") in self.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            acct = cp.get("account_id")
            cust = get_path(ev, "customer.id")
            if acct is None or cust is None:
                return MISSING
            for r in reversed(self.history):
                if (r.type == "BENEFICIARY_ADD" and same(get_path(r.ev, "customer.id"), cust)
                        and same(get_path(r.ev, "beneficiary.account_id"), acct)):
                    return (self.cur.t - r.t) // 60
            return MISSING
        return MISSING
