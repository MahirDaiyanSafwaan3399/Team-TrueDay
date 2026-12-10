"""Request validation (Problem Statement §7, §8.4).

Returns None when an event is structurally valid, else the error code.
Session/account lookups (UNKNOWN_SESSION / UNKNOWN_ACCOUNT) happen in the engine.
"""
from __future__ import annotations

from .timeutil import parse_date, parse_ts

MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT


class Invalid(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# ---- field checkers: raise Invalid on a problem -------------------------------------------

def _str(v):
    if not isinstance(v, str):
        raise Invalid(INVALID_FIELD)


def _bool(v):
    if not isinstance(v, bool):
        raise Invalid(INVALID_FIELD)


def _pos_int(v):
    if not _is_int(v) or v <= 0:
        raise Invalid(INVALID_FIELD)


def _nonneg_int(v):
    if not _is_int(v) or v < 0:
        raise Invalid(INVALID_FIELD)


def _ts(v):
    if parse_ts(v) is None:
        raise Invalid(INVALID_FIELD)


def _enum(allowed):
    def check(v):
        if not isinstance(v, str) or v not in allowed:
            raise Invalid(INVALID_FIELD)
    return check


def _required(obj: dict, name: str, check):
    if name not in obj or obj[name] is None:
        raise Invalid(MISSING_FIELD)
    check(obj[name])


def _object(fields):
    """Checker for a nested object with the given (name, checker) required fields."""
    def check(v):
        if not isinstance(v, dict):
            raise Invalid(INVALID_FIELD)
        for name, sub in fields:
            _required(v, name, sub)
    return check


_customer = _object([
    ("id", _str),
    ("segment", _enum(SEGMENTS)),
    ("age_band", _enum(AGE_BANDS)),
    ("account_age_days", _nonneg_int),
    ("last_active_days", _nonneg_int),
    ("avg_monthly_out", _nonneg_int),
    ("home_geo", _str),
])


def _counterparty(v):
    if not isinstance(v, dict):
        raise Invalid(INVALID_FIELD)
    for name in ("account_id", "bank", "name"):
        _required(v, name, _str)
    # first_seen: the key is required, its value may be null or a YYYY-MM-DD date.
    if "first_seen" not in v:
        raise Invalid(MISSING_FIELD)
    fs = v["first_seen"]
    if fs is not None and parse_date(fs) is None:
        raise Invalid(INVALID_FIELD)


_merchant = _object([("id", _str), ("category", _str), ("country", _str)])
_beneficiary = _object([("account_id", _str), ("bank", _str), ("name", _str)])


def _accounts(v):
    if not isinstance(v, list):
        raise Invalid(INVALID_FIELD)
    seen = set()
    for acc in v:
        if not isinstance(acc, dict):
            raise Invalid(INVALID_FIELD)
        _required(acc, "account_id", _str)
        _required(acc, "customer_id", _str)
        _required(acc, "balance", _nonneg_int)
        if acc["account_id"] in seen:
            raise Invalid(INVALID_FIELD)
        seen.add(acc["account_id"])


def _ruleset(v):
    if not isinstance(v, dict):
        raise Invalid(INVALID_FIELD)


_config = _object([
    ("night_start", _ts),
    ("night_end", _ts),
    ("hold_capacity_per_hour", _nonneg_int),
    ("gap_timeout_ms", _nonneg_int),
    ("accounts", _accounts),
    ("rules", _ruleset),
])

C = ("customer", _customer)
ACC = ("account_id", _str)
AMT = ("amount", _pos_int)

TYPE_FIELDS: dict[str, list] = {
    "ANALYST_VERDICT": [("ref_seq", _pos_int), ("verdict", _enum(VERDICTS))],
    "BENEFICIARY_ADD": [C, ("beneficiary", _beneficiary)],
    "BILL_PAY": [C, ACC, AMT, ("biller_category", _str)],
    "CARD_TXN": [C, ACC, AMT, ("card_id", _str), ("merchant", _merchant),
                 ("entry_mode", _enum(ENTRY_MODES))],
    "DEVICE_CHANGE": [C, ("old_device_id", _str), ("new_device_id", _str)],
    "LOGIN": [C, ("device_id", _str), ("geo", _str), ("success", _bool)],
    "MFS_CASHOUT": [C, ACC, AMT, ("agent_id", _str), ("geo", _str)],
    "PASSWORD_RESET": [C, ("device_id", _str), ("method", _str)],
    "REMITTANCE_IN": [C, ACC, AMT, ("source_country", _str)],
    "RULES_UPDATE": [("rules", _ruleset)],
    "SALARY_CREDIT": [C, ACC, AMT, ("source", _str)],
    "SESSION_END": [],
    "SESSION_START": [("config", _config)],
    "SIM_SWAP": [C],
    "TRANSFER": [C, ACC, AMT, ("rail", _enum(RAILS)), ("device_id", _str), ("geo", _str),
                 ("counterparty", _counterparty)],
}

HAS_MEMO = {"TRANSFER", "MFS_CASHOUT"}


def validate(ev) -> str | None:
    """Validate one decoded request body. Returns an error code or None."""
    try:
        if not isinstance(ev, dict):
            return "MALFORMED_JSON"
        _required(ev, "session_id", _str)
        _required(ev, "seq", _pos_int)
        _required(ev, "type", _str)
        _required(ev, "ts", _ts)
        _required(ev, "received_at", _ts)
        fields = TYPE_FIELDS.get(ev["type"])
        if fields is None:
            return UNKNOWN_TYPE
        for name, check in fields:
            _required(ev, name, check)
        if ev["type"] in HAS_MEMO:
            memo = ev.get("memo")
            if memo is not None and not isinstance(memo, str):
                raise Invalid(INVALID_FIELD)
    except Invalid as e:
        return e.code
    return None
