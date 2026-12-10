"""Condition evaluation (Rule Language §1.3-1.4) and rule-engine decision (§1.2, PS §10.2 step 4).

Every condition is exactly true or false; nothing raises. A leaf on a missing/null fact,
or on a type the operator/value does not accept, is false (including neq / not_in).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from .keywords import GRADED_FACTS, MISSING, jtype, same

OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"})
DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = frozenset({"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                     "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"})
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(v, op: str, value) -> bool:
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op == "eq":
        return same(v, value)
    if op == "neq":
        return jtype(v) == jtype(value) and v != value
    if op in ("gt", "gte", "lt", "lte"):
        if jtype(v) != "int" or jtype(value) != "int":
            return False
        if op == "gt":
            return v > value
        if op == "gte":
            return v >= value
        if op == "lt":
            return v < value
        return v <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(same(v, e) for e in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list):
            return False
        hay = _norm(v)
        return any(isinstance(e, str) and _norm(e) in hay for e in value)
    return False


def eval_cond(c, get) -> bool:
    if not isinstance(c, dict):
        return False
    if "all" in c:
        kids = c["all"]
        return isinstance(kids, list) and all(eval_cond(k, get) for k in kids)
    if "any" in c:
        kids = c["any"]
        return isinstance(kids, list) and any(eval_cond(k, get) for k in kids)
    if "not" in c:
        return not eval_cond(c["not"], get)
    fact = c.get("fact")
    if not isinstance(fact, str):
        return False
    return eval_leaf(get(fact), c.get("op"), c.get("value"))


def facts_read(c, out: list) -> list:
    """Collect fact names read by a condition, in first-seen order."""
    if isinstance(c, dict):
        for key in ("all", "any"):
            if isinstance(c.get(key), list):
                for k in c[key]:
                    facts_read(k, out)
                return out
        if "not" in c:
            return facts_read(c["not"], out)
        f = c.get("fact")
        if isinstance(f, str) and f not in out:
            out.append(f)
    return out


@dataclass
class Rule:
    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass
class Ruleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list  # list[Rule], already sorted by (priority, id)

    def enabled_rules(self):
        return [r for r in self.rules if r.enabled]


def parse_default(rules_json) -> tuple[str, str]:
    d = rules_json.get("default") if isinstance(rules_json, dict) else None
    dec = d.get("decision") if isinstance(d, dict) else None
    rea = d.get("reason") if isinstance(d, dict) else None
    if dec not in DECISIONS:
        dec = "APPROVE"
    if rea not in REASONS:
        rea = "NONE"
    return dec, rea


@dataclass
class EngineResult:
    decision: str
    reason_codes: list
    matched: list        # matched rule ids, evaluation order
    freeze: bool         # some matched DECLINE rule has freeze
    facts: dict


def run_rules(rs: Ruleset, ctx) -> EngineResult:
    enabled = rs.enabled_rules()

    # facts: every built-in fact / feature read by any enabled rule (not event.* fields).
    names: list = []
    for r in enabled:
        facts_read(r.when, names)
    facts = {}
    for n in names:
        if n in GRADED_FACTS:
            v = ctx.get(n)
            facts[n] = None if v is MISSING else v

    matched: list[Rule] = []
    for r in enabled:
        if eval_cond(r.when, ctx.get):
            matched.append(r)
            if r.stop:
                break

    if not matched:
        return EngineResult(rs.default_decision, [rs.default_reason], [], False, facts)

    # Combination policy: the most severe matched decision wins (DECLINE > HOLD > APPROVE);
    # reason codes are the matched rules' fraud families in evaluation order, de-duplicated,
    # with NONE only when nothing else is reported.
    decision = max((r.decision for r in matched), key=lambda d: SEVERITY[d])
    reasons: list = []
    for r in matched:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    if not reasons:
        reasons = ["NONE"]
    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched)
    return EngineResult(decision, reasons, [r.id for r in matched], freeze, facts)
