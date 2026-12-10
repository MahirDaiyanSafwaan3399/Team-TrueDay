"""Deterministic compiler: spoken English rule text -> exact rule (Rule Language §1).

No AI service is used. The desk's published conventions (§1.7) make every text map to
exactly one rule, and this module exploits them directly:

  * Outcome words are fixed ("approve/hold/decline it", "as an account takeover",
    "freeze the account", "don't check any further rules" / "keep checking the rest").
  * Numbers are digits, open text values are in double quotes, operators use a closed
    vocabulary ("X or more", "at least X", "more than X", "is one of", ...).
  * Grouping is always explicit ("both ... and", "either ... or", "all of these:",
    "any one of these:", "three things: ...", "it is not the case that ...").
  * Facts are named by their meaning from the keyword table; features are identified by
    (what is aggregated, which event types, which key, which window, current included?).

Pipeline:  preprocess (protect quotes / lists / parentheses / type lists / operator
phrases)  ->  outcome extraction  ->  structural parse into all/any/not  ->  leaf parse
(operator + value + fact classification).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .keywords import FEATURES


class ParseError(Exception):
    pass


# =============================================================================================
# Vocabulary
# =============================================================================================
REASON_PHRASES = [
    ("ACCOUNT_TAKEOVER", r"account[ -]?takeovers?"),
    ("MULE_ACTIVITY", r"mule activity|mule"),
    ("SOCIAL_ENGINEERING_SCAM", r"social[ -]engineering(?: scams?)?"),
    ("CARD_TESTING", r"card[ -]testing"),
    ("DORMANT_REACTIVATION", r"dormant(?:[ -]account)? reactivations?"),
]

RAILS = {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"}
ENTRY = {"online": "ONLINE", "pos": "POS"}
SEGMENT_WORDS = [
    ("EXPAT_FAMILY", r"expat[_ ]famil(?:y|ies)|expat"),
    ("ELDERLY", r"elderly"),
    ("STUDENT", r"students?"),
    ("SALARIED", r"salaried"),
    ("BUSINESS", r"business(?:es)?"),
    ("GENERAL", r"general"),
]
AGE_BANDS = ["18-25", "26-35", "36-45", "46-59", "60+"]
EVENT_TYPE_WORDS = [
    ("MFS_CASHOUT", r"(?:mfs )?cashouts?"),
    ("CARD_TXN", r"card payments?|card transactions?|card purchases?"),
    ("BILL_PAY", r"bill payments?"),
    ("TRANSFER", r"transfers?"),
    ("SALARY_CREDIT", r"salary credits?"),
    ("REMITTANCE_IN", r"(?:incoming )?remittances?"),
    ("LOGIN", r"logins?"),
    ("SIM_SWAP", r"sim swaps?"),
    ("DEVICE_CHANGE", r"device changes?"),
    ("PASSWORD_RESET", r"password resets?"),
    ("BENEFICIARY_ADD", r"beneficiary adds?"),
    ("ANALYST_VERDICT", r"analyst verdicts?"),
]
OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})

# Filter tag of every feature (used to pick between features with equal shape).
FEATURE_FILTER = {
    "f.dev_big_60m": "big", "f.small_card_10m": "small", "f.dev_fail_30m": "failed",
    "f.failed_25m": "failed", "f.mins_since_fail": "failed", "f.mins_since_login": "success",
    "f.out_new_sum_90m": "newpayee",
}
for _n in (20, 30, 45, 60):
    FEATURE_FILTER[f"f.failed_logins_{_n}m"] = "failed"

KEY_OF = {"account_id": "account", "customer.id": "customer", "card_id": "card",
          "device_id": "device", "counterparty.account_id": "payee"}

NUM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10}


# =============================================================================================
# Placeholders
# =============================================================================================
def _letters(n: int) -> str:
    n += 1
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(97 + r) + out
    return out


PH_RE = re.compile(r"⟦([qlptx])([a-z]+)⟧")


@dataclass
class Ctx:
    quotes: list = field(default_factory=list)   # q: original quoted strings
    lists: list = field(default_factory=list)    # l: list of raw item tokens
    parens: list = field(default_factory=list)   # p: lowercase text inside ( )
    tlists: list = field(default_factory=list)   # t: lowercase text of an event-type list
    last_types: set = field(default_factory=set)  # event types of the previous condition (anaphora)
    last_fact: str | None = None                  # fact of the previous condition (elliptic comparisons)

    def add(self, kind: str, store: list, value) -> str:
        store.append(value)
        return f" ⟦{kind}{_letters(len(store) - 1)}⟧ "

    def get(self, kind: str, letters: str):
        idx = 0
        for ch in letters:
            idx = idx * 26 + (ord(ch) - 96)
        idx -= 1
        return {"q": self.quotes, "l": self.lists, "p": self.parens, "t": self.tlists}[kind][idx]

    def expand(self, s: str) -> str:
        """Expand p/t placeholders back to their text (for fact classification)."""
        def rep(m):
            k, letters = m.group(1), m.group(2)
            if k in "pt":
                return " " + self.expand(self.get(k, letters)) + " "
            return m.group(0)
        return PH_RE.sub(rep, s)


# =============================================================================================
# Preprocessing
# =============================================================================================
_EVENT_WORDS = r"(?:mfs cashouts?|cashouts?|card payments?|bill payments?|transfers?|salary credits?|incoming remittances?|remittances?|" \
               r"logins?|sim swaps?|device changes?|password resets?|beneficiary adds?|analyst verdicts?)"
_SEGMENT_ITEM = r"(?:(?:elderly|students?|salaried|business(?:es)?|expat[_ ]famil(?:y|ies)|general)(?: customers?)?)"
_ITEM = r"(?:18-25|26-35|36-45|46-59|60\+|the number -?\d+|the string\s+⟦q[a-z]+⟧|the boolean (?:true|false)|⟦q[a-z]+⟧|-?\d+|true|false|null|" \
        r"npsb|beftn|rtgs|internal|online|pos|point of sale|" + _SEGMENT_ITEM + r"|fraud|legit|" + _EVENT_WORDS + r")"
_SEP = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)"
_LIST_RE = re.compile(
    r"(?<!any )(?<!at least )\b(one of|none of|containsany)\s*(?:(?:these|the following)(?: (?:values|words|strings|texts|terms|phrases|items))?\s*:?\s*)?"
    r"(" + _ITEM + r"(?:" + _SEP + _ITEM + r")*)(?![\w+])")
_TYPE_NOUN = r"(?:outgoing payments?|(?:mfs )?cashouts?|card payments?|bill payments?|transfers?|logins?|sim swaps?|device changes?|password resets?)"
_TLIST_RE = re.compile(r"\b" + _TYPE_NOUN + r"(?:(?:\s*,\s*(?:or |and )?|\s+or\s+|\s+and\s+)(?:an? )?" + _TYPE_NOUN + r")+\b")


def preprocess(text: str) -> tuple[str, Ctx]:
    ctx = Ctx()
    # 1. quoted strings (kept verbatim, including case and Bangla)
    s = re.sub(r'"([^"]*)"|“([^”]*)”', lambda m: ctx.add("q", ctx.quotes, m.group(1) if m.group(1) is not None else m.group(2)), text)
    # 2. normalisation
    s = re.sub(r"\s+", " ", s.lower())
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'")
    s = re.sub(r"[–—]", " , ", s)
    s = re.sub(r"\bcash[- ]?outs?\b", "cashout", s)
    s = re.sub(r"\blog[- ]ins?\b", "login", s)
    s = re.sub(r"\bsim[- ]card\b", "sim", s)
    s = re.sub(r"\b(?:won't|wont)\b", "will not", s)
    s = re.sub(r"\b(?:don't|dont)\b", "do not", s)
    s = re.sub(r"\b(?:isn't|isnt)\b", "is not", s)
    s = re.sub(r"\b(?:hasn't|haven't)\b", "has not", s)
    s = re.sub(r"\bit's\b", "it is", s)
    s = re.sub(r"\(?\s*(?:with )?both ends(?: of the window)? (?:are )?included\s*\)?", " ", s)
    s = re.sub(r"\b(?:tk|bdt)\b\.?", " taka ", s)
    # verb forms of event-type lists ("logged in or made transfers")
    s = re.sub(r"\blogged in or (?:made |sent )?transfers?\b|\blogged in or transferred\b", "logins or transfers", s)
    s = re.sub(r"\b(?:made |sent )?transfers? or logged in\b", "transfers or logins", s)
    # "for elderly customers whose amount is ..." -> segment condition + the rest
    s = re.sub(r"\bfor (" + _SEGMENT_ITEM + r") (?:whose|where|with|if|when)\b", r"the customer segment is \1 and", s)
    # enumerators inside spoken lists
    s = re.sub(r"(^|[,;:]\s*)(?:first|second|third|fourth|fifth|sixth|firstly|secondly|thirdly|lastly|finally)\s*,\s*", r"\1", s)
    # 3. operator phrases that contain connector words
    s = re.sub(r"\b(?:is|are|was|were) (?:missing or (?:is )?null|null or missing|missing|absent)\b", " ismissing ", s)
    s = re.sub(r"\bor (?:more|above|higher|greater|over)\b", " ormore ", s)
    s = re.sub(r"\bor (?:less|fewer|below|lower|under)\b", " orless ", s)
    s = re.sub(r"\bcity or district\b|\bdistrict or city\b", "citydistrict", s)
    s = re.sub(r"\bcontains? (?:any|one) of (?:these|the following)(?: (?:words|strings|texts|phrases|terms|values))?\s*,?\s*\(?\s*(?:when |while )?ignoring (?:the )?(?:case|capitali[sz]ation)\s*\)?\s*:?",
               " containsany ", s)
    # 4. empty lists / empty groups
    s = re.sub(r"\bcontains? (?:any|one) of an empty list(?: of (?:values|words|strings|texts|phrases|terms))?\s*,?\s*\(?\s*(?:when |while )?(?:ignoring (?:the )?case)?\s*\)?\s*,?\s*(?:which (?:is|can) never (?:be )?true)?",
               lambda m: " containsany" + ctx.add("l", ctx.lists, []), s)
    s = re.sub(r"\b(?:all|every one|each) of an empty list of conditions(?: (?:are|is) (?:met|true))?(?:\s*,?\s*which is always true)?", " ⟦xa⟧ ", s)
    s = re.sub(r"\b(?:any|at least one) (?:one )?of an empty list of conditions(?: (?:are|is) (?:met|true))?(?:\s*,?\s*which is never true)?", " ⟦xb⟧ ", s)
    s = re.sub(r"\b(?:is )?one of an empty list(?: of values)?(?:\s*,?\s*which (?:is|can) never (?:be )?true)?",
               lambda m: " is one of" + ctx.add("l", ctx.lists, []), s)
    s = re.sub(r"\b(?:is )?none of an empty list(?: of values)?(?:\s*,?\s*which is always true)?",
               lambda m: " is none of" + ctx.add("l", ctx.lists, []), s)

    # "the event is a card payment or a bill payment" -> event type in a list
    s = re.sub(r"\b(the event|it|this|the payment|the transaction) is (?:an? )?(" + _EVENT_WORDS + r")((?:\s*,\s*(?:an? )?" + _EVENT_WORDS + r")*)\s*,?\s+or\s+(?:an? )?(" + _EVENT_WORDS + r")\b",
               lambda m: f"{m.group(1)} type is one of {m.group(2)}{m.group(3)}, {m.group(4)}", s)
    # 5. value lists after one of / none of / containsany
    def list_rep(m):
        items = re.findall(_ITEM, m.group(2))
        return f" {m.group(1)} " + ctx.add("l", ctx.lists, items)
    s = _LIST_RE.sub(list_rep, s)
    # 6. parentheses (innermost first)
    while True:
        new = re.sub(r"\(([^()]*)\)", lambda m: ctx.add("p", ctx.parens, m.group(1)), s)
        if new == s:
            break
        s = new
    # 7. event-type lists ("transfers or logins", "transfers, cashouts, card payments or bill payments")
    s = _TLIST_RE.sub(lambda m: ctx.add("t", ctx.tlists, m.group(0)), s)
    # 8. glue phrases
    s = re.sub(r",?\s*(?:and\s+)?(?:on top of (?:all |both )?(?:of )?(?:those|that|this|these|them)(?: (?:two|three|conditions))?|in addition(?: to (?:that|those|this))?|as well as|and also|together with)\s*,?", " and ", s)
    s = re.sub(r"\band\s*(?:,\s*)?and\b", "and", s)
    s = re.sub(r"\s*([,;:])\s*", r" \1 ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s, ctx


# =============================================================================================
# Outcome
# =============================================================================================
_DECISION_RE = re.compile(
    r"(?:,|;)?\s*(?:and\s+|then\s+|so\s+|we\s+|you\s+|should\s+|must\s+|will\s+|always\s+)*"
    r"(?:(approve|hold|decline)\s+(?:it|this|that|the (?:payment|transaction|event|transfer|request|money event|cashout|card payment|bill payment))"
    r"(?:\s+for\s+(?:the\s+)?(?:analysts?|analyst review|review|manual review)(?:\s+to\s+(?:review|look at))?)?"
    r"|(?:it|this|the (?:payment|transaction|event|transfer))?\s*(?:should|must|will|is to)\s+be\s+(approved|held|declined)"
    r"(?:\s+for\s+(?:the\s+)?(?:analysts?|review|manual review))?)")
_REASON_RE = re.compile(
    r"(?:,|;)?\s*(?:and\s+)?(?:(?:as|for)\s+(?:an?\s+|being\s+an?\s+)?(" + "|".join(p for _, p in REASON_PHRASES) + r")"
    r"|with\s+(?:no|a)\s+(?:fraud\s+)?reason(?: of none)?|with\s+no\s+fraud(?:\s+family)?)")
_FREEZE_RE = re.compile(r"(?:,|;)?\s*(?:and\s+)?(?:also\s+|then\s+)?freeze\s+(?:the|their|this|that)\s+account")
_STOP_RE = re.compile(
    r"(?:,|;)?\s*(?:and\s+)?(?:once (?:that|this|it) (?:matches|happens)\s*,?\s*|after that\s*,?\s*|then\s+|in that case\s*,?\s*)?"
    r"(?:do not|never)\s+(?:check|evaluate|look at|consider)\s+any\s+(?:further|more|other|later)\s+rules")
_CONT_RE = re.compile(
    r"(?:,|;)?\s*(?:and\s+)?(?:then\s+)?keep\s+checking\s+the\s+rest(?:\s+of\s+the\s+rules)?")


@dataclass
class Outcome:
    decision: str
    reason: str
    freeze: bool
    stop: bool


def extract_outcome(s: str) -> tuple[Outcome, str]:
    decisions = []
    for m in _DECISION_RE.finditer(s):
        w = (m.group(1) or m.group(2) or "")
        decisions.append("APPROVE" if w.startswith("approv") else "HOLD" if w.startswith(("hold", "held")) else "DECLINE")
    if len(set(decisions)) != 1:
        raise ParseError(f"decision words: {decisions}")
    reasons = []
    for m in _REASON_RE.finditer(s):
        phrase = m.group(1)
        if phrase is None:
            reasons.append("NONE")
        else:
            for code, pat in REASON_PHRASES:
                if re.fullmatch(pat, phrase):
                    reasons.append(code)
                    break
    if len(set(reasons)) != 1:
        raise ParseError(f"reason words: {reasons}")
    freeze = bool(_FREEZE_RE.search(s))
    has_stop, has_cont = bool(_STOP_RE.search(s)), bool(_CONT_RE.search(s))
    if has_stop == has_cont:
        raise ParseError("stop flag not stated exactly once")
    decision = decisions[0]
    out = Outcome(decision, reasons[0], freeze and decision == "DECLINE", has_stop)
    # remove every outcome phrase -> condition text
    for rx in (_DECISION_RE, _REASON_RE, _FREEZE_RE, _STOP_RE, _CONT_RE):
        s = rx.sub(" , ", s)
    return out, s


# =============================================================================================
# Structure
# =============================================================================================
_TOKEN_RE = re.compile(r"⟦[a-z]+⟧|[a-z0-9_+'\-]+|[,;:]")
_CONNECTORS = {",", ";", "and", "or"}
_NOT_RE = re.compile(r"^(?:(?:it is|it's|that it is) )?not the case that\b|^(?:it is )?not true that\b|^it is false that\b")
_N = r"(?:two|three|four|five|six|seven|eight|nine|ten|\d+)"
_LEADIN = r"(?:(?:look for|check for|watch for|check|consider|we need|there are|you see|we see)\s+)?"
_ALL_INTRO_RE = re.compile(
    r"^" + _LEADIN + r"(?:(?:all|each|every one|both) (?:" + _N + r" )?of (?:these|the following|the next|them)(?: " + _N + r")?"
    r"|(?:all )?(?:the following )?" + _N + r" (?:things|conditions|checks|signals|facts)"
    r"|the following (?:things|conditions))\b[^:]*:")
_ANY_INTRO_RE = re.compile(
    r"^" + _LEADIN + r"(?:any (?:one |single )?of (?:these|the following)(?: " + _N + r")?|at least one of (?:these|the following)(?: " + _N + r")?"
    r"|one or more of (?:these|the following)|either of (?:these|the following)(?: two)?)\b[^:]*:")
_MODIFIER_RE = re.compile(
    r"^(?:(?:not counting|excluding|without counting|including|counting|plus|also counting)\s+(?:this|the current|the present)(?:\s+[a-z]+){0,2}(?:\s+(?:too|as well|also))?"
    r"|(?:with\s+)?(?:this|the current)(?:\s+[a-z]+){0,2}\s+(?:is\s+|being\s+)?(?:not\s+)?(?:included|excluded|counted|counting|counts)(?:\s+(?:too|as well|also|in))?"
    r"|(?:this|the current)(?:\s+[a-z]+){0,2}\s+(?:also counts|counts too|too|does not count|not included|not counted)"
    r"|if it qualifies|(?:both ends|ends) included|each|in total|in all|altogether|combined"
    r"|counted from .*|measured from .*|since (?:it was )?opened)"
    r"(?:\s+if it is an? [a-z]+(?: [a-z]+)?)?$")
_LEAD_RE = re.compile(r"^(?:[,;:.]|(?:and|or|then|if|when|whenever|where|provided that|in case|so|also|only)\b)\s*")


_JUNK_RE = re.compile(
    r"^(?:(?:when|if|once|whenever)\s+)?(?:all|both|each|any|either|that|this|these|those|it|they|all of them|both of them)"
    r"(?:\s+(?:two|three|four|five|six|of them|of these|of those|things|conditions))?\s*"
    r"(?:'s|is|are)?\s*"
    r"(?:hold|holds|true|are true|is true|the case|is the case|so|is so|match|matches|happen|happens|apply|applies|come together|are met|is met|met)$|^$")


def _clean(s: str) -> str:
    s = s.strip()
    prev = None
    while prev != s:
        prev = s
        s = _LEAD_RE.sub("", s).strip()
        s = re.sub(r"\s*(?:,|;|:|\bthen|\band|\bor)\s*$", "", s).strip()
    return s


class _Parser:
    def __init__(self, text: str, ctx: Ctx):
        self.toks = _TOKEN_RE.findall(text)
        self.i = 0
        self.ctx = ctx
        self.depth = 0
        self.semi: list[bool] = []   # per list level: has ';' been used as a separator?

    def rest(self) -> str:
        return " ".join(self.toks[self.i:])

    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else None

    def parse(self):
        node = self.parse_seq(frozenset())
        if self.i < len(self.toks):
            raise ParseError(f"trailing text: {self.rest()!r}")
        return node

    def _connector(self, stops):
        """Consume a connector; return 'and' / 'or' / ',' or None."""
        t = self.peek()
        if t is None or t in stops:
            return None
        if t in (",", ";"):
            nxt = self.peek(1)
            if nxt in ("and", "or") and nxt not in stops:
                self.i += 2
                return nxt
            if nxt in stops:
                return None
            self.i += 1
            return ","
        if t in ("and", "or"):
            self.i += 1
            return t
        return None

    def parse_seq(self, stops, force=None, nested=False, parent_semi=False):
        local = stops | {";"} if (nested and parent_semi) else stops
        self.semi.append(False)
        try:
            ops = [self.parse_operand(local)]
            kinds = []
            while self.peek() is not None:
                save = self.i
                k = self._connector(local)
                if k is None:
                    break
                if self.peek() is None or self.peek() in local:
                    self.i = save
                    break
                if self.toks[save] == ";":
                    self.semi[-1] = True
                if nested and not kinds and self.toks[save] != ";":
                    # this nested list separates its items with commas: a ';' closes it
                    local = local | {";"}
                ops.append(self.parse_operand(local))
                kinds.append(k)
        finally:
            self.semi.pop()
        if force:
            return {force: _flatten(force, ops)}
        if len(ops) == 1:
            return ops[0]
        if "or" in kinds and "and" not in kinds:
            return {"any": _flatten("any", ops)}
        if "and" in kinds and "or" in kinds:
            # never spoken by the desk; 'and' binds tighter
            groups, cur = [], [ops[0]]
            for k, o in zip(kinds, ops[1:]):
                if k == "or":
                    groups.append(cur)
                    cur = [o]
                else:
                    cur.append(o)
            groups.append(cur)
            return {"any": [g[0] if len(g) == 1 else {"all": _flatten("all", g)} for g in groups]}
        return {"all": _flatten("all", ops)}

    def parse_operand(self, stops):
        while self.peek() in (",", ";", ":"):
            self.i += 1
        rest = self.rest()
        m = _NOT_RE.match(rest)
        if m:
            self._skip_chars(m.end())
            if self.peek() == ":":
                self.i += 1
            return {"not": self.parse_operand(stops)}
        for rx, kind in ((_ALL_INTRO_RE, "all"), (_ANY_INTRO_RE, "any")):
            m = rx.match(rest)
            if m:
                self._skip_chars(m.end())
                # a list nested inside another spoken list ends at ';' (outer separator)
                parent_semi = bool(self.semi and self.semi[-1])
                nested = self.depth > 0
                self.depth += 1
                try:
                    return self.parse_seq(stops, force=kind, nested=nested, parent_semi=parent_semi)
                finally:
                    self.depth -= 1
        t = self.peek()
        if t in ("both", "either"):
            want = "and" if t == "both" else "or"
            self.i += 1
            left = self.parse_operand(stops | {want})
            if self.peek() == ",":
                self.i += 1
            if self.peek() != want:
                raise ParseError(f"'{t}' without '{want}'")
            self.i += 1
            right = self.parse_operand(stops)
            return {"all" if t == "both" else "any": [left, right]}
        if t == "⟦xa⟧":
            self.i += 1
            return {"all": []}
        if t == "⟦xb⟧":
            self.i += 1
            return {"any": []}
        start = self.i
        while True:
            while self.peek() is not None and self.peek() not in _CONNECTORS and self.peek() not in stops:
                self.i += 1
            leaf = " ".join(self.toks[start:self.i])
            if not leaf:
                raise ParseError(f"empty condition near {self.rest()!r}")
            try:
                node = parse_leaf(leaf, self.ctx)
                # trailing modifiers after a comma (", not counting this one", ", this transfer
                # included") belong to this condition
                if self.peek() == ",":
                    j = self.i + 1
                    while j < len(self.toks) and self.toks[j] not in _CONNECTORS and self.toks[j] not in stops:
                        j += 1
                    frag = " ".join(self.toks[self.i + 1:j])
                    if frag and _MODIFIER_RE.match(frag):
                        self.i = j
                        return parse_leaf(leaf + " , " + frag, self.ctx)
                return node
            except ParseError as e:
                # A comma / 'and' / 'or' inside one fact description ("..., counting this one
                # too, is more than 80000", "logged in or made transfers"): keep reading.
                if self.peek() is None or self.peek() in stops or "no comparison" not in str(e):
                    raise
                self.i += 1

    def _skip_chars(self, nchars: int):
        consumed = 0
        while self.i < len(self.toks) and consumed < nchars:
            consumed += len(self.toks[self.i]) + 1
            self.i += 1


def _flatten(kind, ops):
    out = []
    for o in ops:
        if isinstance(o, dict) and list(o) == [kind] and o[kind]:
            out.extend(o[kind])
        else:
            out.append(o)
    return out


# =============================================================================================
# Leaves
# =============================================================================================
_VAL = r"(?:18-25|26-35|36-45|46-59|60\+|the number -?\d+|the string\s+⟦q[a-z]+⟧|the boolean (?:true|false)|the value (?:-?\d+|⟦q[a-z]+⟧|true|false|null)|⟦q[a-z]+⟧|-?\d+|true|false|null)"
_ENUMW = r"(?:(?:an?\s+|one of our\s+)?(?:npsb|beftn|rtgs|internal|online|pos|point of sale|" + _SEGMENT_ITEM[3:-1] + r"|fraud|legit|" + _EVENT_WORDS[3:-1] + r"))"
_WINDOW_RE = re.compile(
    r"(?:\b(?:in|during|over|within|for|across|from)\s+)?(?:the\s+)?(?:last\s+|past\s+|previous\s+|preceding\s+)?(\d+)\s+minutes?\s+"
    r"(?:before|prior to|preceding|leading up to)(?:\s+(?:this|the current|the|it))?"
    r"(?:\s+(?:one|event|payment|transaction|transfer|cashout|card payment|bill payment|request|money event))?\b"
    r"|\b(?:in|during|over|within)\s+(?:the\s+(?:last|past|previous)|those|these|the same)\s+(\d+)\s+minutes?\b")
_INCL_RE = re.compile(
    r"(?<!not )(?<!without )\b(?:including|counting|plus|together with|along with)\s+(?:this|the current|the present)(?:\s+one|\s+event|\s+payment|\s+transfer|\s+transaction|\s+cashout|\s+card payment)?"
    r"|\b(?:this|the current)(?:\s+one|\s+event|\s+payment|\s+transfer|\s+transaction|\s+cashout|\s+card payment)?\s+(?:is\s+)?(?:included|counted|counts(?:\s+too|\s+as well)?|also counts|too)\b"
    r"|\balso count(?:s|ing)?\s+(?:this|the current)\b|\bif it qualifies\b|\bthe current (?:one|event|payment|transfer) also counts\b")
_EXCL_RE = re.compile(
    r"\b(?:not counting|excluding|without counting|not including)\s+(?:this|the current|the present)(?:\s+(?:one|event|payment|transfer|transaction|cashout|card payment|bill payment|login))?"
    r"|\b(?:this|the current)(?:\s+(?:one|event|payment|transfer|transaction|cashout|card payment|bill payment))?\s+(?:is\s+)?(?:excluded|not counted|not included|does not count)\b")


@dataclass
class OpVal:
    op: str
    value: object
    span: tuple
    raw: str = ""   # unquoted enum word when the value is a bare word


def _typed_value(tok: str, ctx: Ctx):
    tok = re.sub(r"\s+", " ", tok.strip())
    if tok in AGE_BANDS:
        return tok
    m = re.fullmatch(r"the number (-?\d+)", tok)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"(?:the string |the value )?⟦q([a-z]+)⟧", tok)
    if m:
        return ctx.get("q", m.group(1))
    m = re.fullmatch(r"(?:the boolean |the value )?(true|false)", tok)
    if m:
        return m.group(1) == "true"
    m = re.fullmatch(r"(?:the value )?(-?\d+)", tok)
    if m:
        return int(m.group(1))
    if tok in ("null", "the value null"):
        return None
    raise ParseError(f"bad value {tok!r}")


def _list_items(letters: str, ctx: Ctx) -> list:
    out = []
    for raw in ctx.get("l", letters):
        if re.fullmatch(_VAL, raw):
            out.append(_typed_value(raw, ctx))
        else:
            out.append(("enum", raw))
    return out


_NUM = r"(the number -?\d+|the string ⟦q[a-z]+⟧|-?\d+)"
_OP_PATTERNS = [
    # (op, regex, value group)
    ("is_missing", re.compile(r"\bismissing\b"), None),
    ("contains_any", re.compile(r"\bcontainsany\s+⟦l([a-z]+)⟧"), "list"),
    ("not_in", re.compile(r"\b(?:is |are |was |were )?none of\s+⟦l([a-z]+)⟧"), "list"),
    ("in", re.compile(r"\b(?:is |are |was |were )?(?:one of|among)\s+⟦l([a-z]+)⟧"), "list"),
    ("neq", re.compile(r"\b(?:is|are|was|were)\s+(?:not equal to|something other than|anything other than|other than|different from|not the same as)\s+(" + _VAL + r"|" + _ENUMW + r")(?![\w+])"), 1),
    ("neq", re.compile(r"\bdoes not equal\s+(" + _VAL + r"|" + _ENUMW + r")(?![\w+])"), 1),
    ("gte", re.compile(r"\b(?:at least|no less than|not less than|a minimum of|no fewer than|not fewer than)\s+" + _NUM), 1),
    ("lte", re.compile(r"\b(?:no more than|not more than|at most|a maximum of|no greater than|not greater than)\s+" + _NUM), 1),
    ("gte", re.compile(_NUM + r"(?:\s+(?!ormore|orless)[a-z']+){0,3}\s+ormore\b"), 1),
    ("lte", re.compile(_NUM + r"(?:\s+(?!ormore|orless)[a-z']+){0,3}\s+orless\b"), 1),
    ("gt", re.compile(r"(?<!no )(?<!not )\b(?:more than|greater than|higher than|larger than|bigger than)\s+" + _NUM), 1),
    ("lt", re.compile(r"(?<!no )(?<!not )\b(?:less than|fewer than|lower than|smaller than)\s+" + _NUM), 1),
    ("eq", re.compile(r"\b(?:is equal to|is exactly|exactly equals|equals|is|are|was|were|reads|says)\s+(" + _VAL + r")(?![\w+])"), 1),
]
# Used only when nothing above matched.
_FALLBACK_PATTERNS = [
    ("eq", re.compile(r"\b(?:is equal to|is exactly|equals|is|are|was|were)\s+(" + _ENUMW + r")(?: customers?)?(?![\w+])"), 1),
    ("eq", re.compile(r"\b(?:done|made|reset|sent|paid|came|comes|happened|occurred|located|based)?\s*(?:by|via|through|using|from|in|at)\s+(" + _VAL + r")(?![\w+])"), 1),
    ("eq", re.compile(r"\b(?:sells?|selling)\s+(" + _VAL + r")(?![\w+])"), 1),
    ("eq", re.compile(r"(?<![\w⟦-])(-?\d+)(?![\w+-])"), 1),
]


def _find_ops(s: str, ctx: Ctx) -> list:
    found = _scan_ops(s, ctx, _OP_PATTERNS)
    if not found:
        for pat in _FALLBACK_PATTERNS:
            found = _scan_ops(s, ctx, [pat])
            if len(found) == 1:
                break
            found = []
    return found


def _scan_ops(s: str, ctx: Ctx, patterns) -> list:
    found = []
    taken = []
    for op, rx, grp in patterns:
        for m in rx.finditer(s):
            span = m.span()
            if any(not (span[1] <= a or span[0] >= b) for a, b in taken):
                continue
            raw = ""
            if grp is None:
                value = None
            elif grp == "list":
                value = _list_items(m.group(1), ctx)
            else:
                tok = re.sub(r"\s+", " ", m.group(grp).strip())
                tok = re.sub(r"^(?:an?|one of our) ", "", tok)
                if re.fullmatch(_VAL, tok):
                    value = _typed_value(tok, ctx)
                else:
                    value, raw = ("enum", tok), tok
            found.append(OpVal(op, value, span, raw))
            taken.append(span)
    found.sort(key=lambda o: o.span[0])
    return found


def _rx(p, s):
    return re.search(p, s) is not None


def _types(d: str) -> set:
    t = set()
    if _rx(r"\boutgoing (?:payments?|transactions?)|\bpayments? (?:going )?out\b|\bmoney going out\b", d):
        t |= OUT4
    if _rx(r"\blogins?\b|\blog in\b|\blogged in\b|\bsign[- ]?ins?\b|\bsigned in\b", d):
        t.add("LOGIN")
    if _rx(r"\btransfers?\b|\btransferred\b", d):
        t.add("TRANSFER")
    if _rx(r"\bcashouts?\b|\bmfs\b", d):
        t.add("MFS_CASHOUT")
    if _rx(r"\bcard (?:payments?|transactions?|purchases?|charges?|txns?)\b|\bpaid (?:by|with) (?:the |this |that )?card\b", d):
        t.add("CARD_TXN")
    if _rx(r"\bbill payments?\b|\bbills?\b", d):
        t.add("BILL_PAY")
    return t


def _key(d: str) -> str | None:
    for word, key in (("device", "device"), ("card", "card"), ("payee", "payee"), ("recipient", "payee"),
                      ("receiving account", "payee"), ("customer", "customer"), ("account", "account")):
        if _rx(r"\b(?:same|this|that|the same|one)\s+" + word, d):
            return key
    if _rx(r"\bfrom (?:this|that|the|one) device\b|\bon (?:this|that|the) device\b", d):
        return "device"
    if _rx(r"\bthey\b|\btheir\b|\bthem\b|\bthe customer\b|\bthis customer\b", d):
        return "customer"
    if _rx(r"\bthe account\b|\bthis account\b", d):
        return "account"
    return None


def _flt(d: str) -> str | None:
    if _rx(r"\bfail(?:ed|ing|ure|ures|s)?\b|\bunsuccessful\b|\bdid not (?:work|succeed)\b|\bwrong password\b", d):
        return "failed"
    if _rx(r"\bsuccessful(?:ly)?\b|\bsucceeded\b|\bworked\b|\bsuccess\b", d):
        return "success"
    if _rx(r"\bnever(?: been)? (?:paid|sent|transferred)|\bnew payees?\b|\bnot paid\b.*\bbefore\b|\bfirst[- ]time payees?\b|\bnever-paid", d):
        return "newpayee"
    return None


def _agg(d: str) -> str | None:
    if _rx(r"\bdifferent\b|\bdistinct\b|\bunique\b|\bseparate\b", d):
        return "distinct"
    if _rx(r"\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b|\bmax\b|\bmost expensive\b|\bgreatest\b", d):
        return "max"
    if _rx(r"\bsum\b|\btotal\b|\badded up\b|\badd up\b|\bcombined\b|\baltogether\b|\bin all\b|\bput together\b|\bhow much\b", d):
        return "sum"
    return None


def _feature_for(agg, types, key, window, include, flt, d) -> str | None:
    """Find the table feature with this shape; None when nothing fits."""
    cands = []
    for name, f in FEATURES.items():
        if f.agg != agg or f.window != window:
            continue
        if set(f.types) != types:
            continue
        if FEATURE_FILTER.get(name) != flt:
            continue
        cands.append((name, f))
    if not cands:
        return None
    if len(cands) > 1 and key is not None:
        keyed = [c for c in cands if KEY_OF[c[1].key] == key]
        cands = keyed or cands
    if len(cands) > 1:
        inc = [c for c in cands if c[1].include_current == bool(include)]
        cands = inc or cands
    if len(cands) > 1 and agg == "distinct":
        # value counted: agents / sending accounts / customers / devices
        want = None
        if _rx(r"\bagents?\b", d):
            want = "agent_id"
        elif _rx(r"\bcustomers?\b|\bpeople\b|\bpersons?\b|\busers?\b", d):
            want = "customer.id"
        elif _rx(r"\bdevices?\b", d):
            want = "device_id"
        elif _rx(r"\baccounts?\b|\bsenders?\b|\bpayers?\b", d):
            want = "account_id"
        if want:
            cands = [c for c in cands if c[1].value == want] or cands
    return cands[0][0]


def _undefined(*parts) -> str:
    return "f.undefined_" + "_".join(str(p) for p in parts if p not in (None, ""))


_UNDEFINED_ATTR = re.compile(
    r"\b(?:score|rating|ratings|level|trust|fingerprint|risk|reputation|credit|kyc|velocity|ip|ip address|email|e-mail|browser|vpn|"
    r"blacklist(?:ed)?|watchlist(?:ed)?|flagged|limit|tier|loyalty|income|salary band|nationality|gender|occupation|"
    r"phone number|mobile number|otp count|attempts? count|chargebacks?|refunds?|disputes?)\b")


def classify(d: str, window, include, flt_filters: set, value, ctx: Ctx | None = None, op: str | None = None) -> str:
    """Map a fact description (lowercase, placeholders expanded) to a keyword."""
    types = _types(d)
    # anaphora: "the total of those payments", "at least 4 of them"
    if not types and ctx is not None and ctx.last_types and _rx(r"\b(?:those|these|them|they|such)\b", d):
        types = set(ctx.last_types)
    if types and ctx is not None:
        ctx.last_types = set(types)
    key = _key(d)
    key_explicit = _rx(r"\b(?:same|this|that|one)\s+(?:device|card|payee|recipient|customer|account)\b", d)
    if _UNDEFINED_ATTR.search(d) and not _rx(r"\bconfirmed\b.*\bfraud|\bfraud\w*\b.*\bconfirmed\b", d):
        return _undefined("unknown", *re.findall(r"[a-z]+", d)[:6])
    flt = _flt(d)
    if "big" in flt_filters:
        flt = "big"
    if "small" in flt_filters:
        flt = "small"
    agg = _agg(d)
    prev = _rx(r"\b(?:previous|last|latest|earlier|prior|most recent|preceding)\b", d)
    is_str_value = isinstance(value, str) or (isinstance(value, list) and value and all(isinstance(v, str) for v in value))

    # ---- things that are values of an earlier event (latest-of features) -------------------
    if _rx(r"\bmemos?\b|\bnotes?\b|\bwrote\b|\bremarks?\b|\bdescriptions?\b|\breference text\b", d):
        if prev:
            return "f.last_out_memo" if "MFS_CASHOUT" in types else "f.last_memo"
        return "event.memo"
    if _rx(r"\bmethod\b|\bhow (?:the |their |his |her )?password was reset\b|\breset (?:was |is |were )?(?:done |made |carried out |performed )?(?:by|via|through|using|with)\b", d):
        return "f.last_reset_method" if (prev or _rx(r"\bpassword resets?\b", d)) and not _rx(r"\bthis (?:password )?reset\b", d) else "event.method"
    if _rx(r"\bnew device\b", d) and window is None and agg is None and not _rx(r"\bminutes?\b", d):
        return "f.new_device"

    # ---- customer profile ---------------------------------------------------------------------
    if _rx(r"\bpercent(?:age)?\b|%|\bpct\b", d):
        return "txn.amount_pct_of_monthly_avg"
    if _rx(r"\b(?:average|avg|usual|typical|normal) monthly\b|\bmonthly (?:average|avg)\b|\bper month\b|\ba month\b", d):
        return "event.customer.avg_monthly_out"
    if _rx(r"\baccount (?:was )?(?:opened|created)\b|\baccount age\b|\bage of (?:the|their) account\b|\bdays old\b|\bopened\b", d):
        if _rx(r"\bpayee\b|\brecipient\b|\bbeneficiar", d):
            return _undefined("payee", "account", "age")   # the table has no payee account age
        return "event.customer.account_age_days"
    if _rx(r"\blast active\b|\blast activity\b|\binactive\b|\bbeen active\b|\blast (?:did|had) any activity\b|\bdormant for\b|\bactive before tonight\b|\bno activity\b|\bwithout (?:any )?activity\b|\bnot active\b", d):
        return "event.customer.last_active_days"
    if _rx(r"\bage band\b|\baged?\b|\byears old\b|\bolder\b|\byounger\b|\bage group\b", d):
        return "event.customer.age_band"
    if _rx(r"\bsegment\b", d) or (_rx(r"\b(?:elderly|students?|salaried|expat|business customers?|general customers?)\b", d) and window is None and agg is None):
        return "event.customer.segment"
    if _rx(r"\b(?:home|usual|normal|regular|registered) (?:city|district|citydistrict|place|location|area|geo|town)\b|\bhome geo\b|\bat home\b|\bhome\b", d):
        if is_str_value:
            return "event.customer.home_geo"
        if _rx(r"\bmade\b|\bhappened\b|\btook place\b|\bwhether\b|\boccurred\b|\b(?:at|in|from) (?:the |their |his |her )?(?:customer'?s? )?(?:home|usual|normal|regular)\b|\bevent'?s? (?:place|location|geo|city)\b", d):
            return "txn.geo_is_home"
        return "event.customer.home_geo" if op in ("is_missing", "eq", "neq", "in", "not_in", "contains_any") and value is not True and value is not False else "txn.geo_is_home"
    if _rx(r"\bown account\b|\bcustomer'?s? account (?:id|number)\b|\baccount (?:id|number)\b", d) and not _rx(r"\bpayee\b", d):
        return "event.account_id"

    # ---- payee facts ---------------------------------------------------------------------------
    if _rx(r"\bconfirmed\b", d) and _rx(r"\bfraud", d):
        return "counterparty.confirmed_fraud"
    if _rx(r"\bfirst (?:paid|sent|transferred|payment|paying)\b|\bfirst time\b.*\bpaid\b", d) and not (window or agg):
        if _rx(r"\bdays?\b", d):
            return "counterparty.first_seen_days"
        if _rx(r"\bdate\b", d) or is_str_value:
            return "event.counterparty.first_seen"
    if (_rx(r"\bbeneficiar", d) or _rx(r"\bsaved\b.*\bpayee\b|\badded\b.*\bpayee\b|\bpayee\b.*\b(?:saved|added)\b", d)) \
            and _rx(r"\bminutes?\b|\bsince\b|\bago\b", d):
        return "counterparty.mins_since_beneficiary_add"

    # ---- windowed / aggregated features --------------------------------------------------------
    if window is not None or agg in ("sum", "max", "distinct"):
        if types & {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"} == OUT4 or (OUT4 <= types):
            types = set(OUT4) | (types - OUT4)
        a = agg
        if a is None:
            # "paid out more than 150000 Taka in outgoing payments" is a sum, not a count
            counting = _rx(r"\bnumber of\b|\bhow many\b|\btimes\b|\bcount\b|\bcounted\b", d)
            a = "sum" if (_rx(r"\btaka\b", d) and not counting and not flt_filters) else "count"
        if a == "sum" and "LOGIN" in types and "TRANSFER" in types:
            flt = None
        if a in ("sum", "count", "max") and flt not in ("failed", "success", "big", "small", "newpayee"):
            flt = None
        if a == "distinct" and flt != "failed":
            flt = None
        if "LOGIN" in types and a == "count" and flt is None and _rx(r"\bfail", d):
            flt = "failed"
        inc = include
        if window is None:
            return _undefined(a, *sorted(types), key)
        name = _feature_for(a, types, key, window, inc, flt, d)
        if name is None and a == "count" and flt == "newpayee":
            name = _feature_for(a, types, key, window, inc, None, d)
        if name is not None and key_explicit and key is not None and KEY_OF[FEATURES[name].key] != key:
            # "the same device had 2 failed logins in the 60 minutes before": no such keyword
            if not (key == "account" and KEY_OF[FEATURES[name].key] == "payee"):
                name = None
        return name or _undefined(a, *sorted(t.lower() for t in types), key, flt, f"{window}m")

    # ---- minutes since ---------------------------------------------------------------------------
    if _rx(r"\bminutes?\b|\bsince\b|\bago\b|\bhow long\b", d) or (op == "is_missing" and prev):
        if _rx(r"\bsim\b", d):
            return "f.mins_since_sim_swap"
        if _rx(r"\bpassword\b|\breset\b", d):
            return "f.mins_since_reset"
        if _rx(r"\bdevice changes?\b|\bchanged? (?:their |the |his |her )?(?:phones?|devices?)\b|\bmoved (?:the|their) account\b|\bswitched (?:to a new |their |the )?(?:phone|device)\b|\bnew device\b", d):
            return "f.mins_since_device_change"
        if "LOGIN" in types or _rx(r"\blog ?in\b", d):
            if flt == "failed":
                return "f.mins_since_fail"
            if flt == "success":
                return "f.mins_since_login"
            return _undefined("since", "login")
        if types >= OUT4 or _rx(r"\boutgoing\b", d):
            return "f.mins_since_out"
        return _undefined("since", *sorted(types))

    # ---- "it is / the payment is an MFS cash-out": the event type ----------------------------
    if (op is None or isinstance(value, tuple)) and _rx(
            r"\b(?:it|this|the event|the payment|the transaction|the money event) is (?:an? )?" + _EVENT_WORDS + r"\s*$", d):
        return "event.type"
    # ---- counts spoken without a window are not in the table ---------------------------------
    # ---- current-event built-ins and fields ------------------------------------------------------
    if _rx(r"\bbalance\b|\bcould still spend\b|\bcan still spend\b|\bavailable\b|\bleft to spend\b|\bspendable\b", d):
        return "account.balance"
    if _rx(r"\bhour\b|\bo'?clock\b|\bclock\b|\btime of day\b", d):
        return "txn.hour"
    if _flt(d) == "newpayee" or _rx(r"\bpayee (?:is )?new\b|\bnew payee\b|\bnever paid\b|\bhas not paid\b|\bnever (?:sent|transferred)\b", d):
        return "counterparty.is_new"
    if _rx(r"\brails?\b|\bsent (?:by|over|via|through|using)\b|\b(?:npsb|beftn|rtgs)\b|\binternal transfer\b|\bsent as an? internal\b|\bwithin the bank\b", d):
        return "event.rail"
    if _rx(r"\bmerchant\b|\bshop\b|\bstore\b|\bsells\b", d):
        if _rx(r"\bcategory\b|\bsells?\b|\bkind of\b|\btype of\b|\bwhat (?:the merchant|it) sells\b", d):
            return "event.merchant.category"
        if _rx(r"\bcountry\b|\bbased\b|\blocated\b", d):
            return "event.merchant.country"
        return "event.merchant.id"
    if _rx(r"\bentry mode\b|\bonline\b|\bpoint of sale\b|\bpoint-of-sale\b|\bin person\b|\bhow the card was used\b|\bcard was (?:used|present)\b", d):
        return "event.entry_mode"
    if _rx(r"\bbiller\b|\bkind of bill\b|\bbill (?:category|type)\b|\btype of bill\b|\bwhat (?:kind of )?bill\b", d):
        return "event.biller_category"
    if _rx(r"\bagent\b", d):
        return "event.agent_id"
    if _rx(r"\bverdict\b", d):
        return "event.verdict"
    if _rx(r"\bremittance\b|\bsource country\b|\bfrom abroad\b|\bcountry (?:it|the money|the remittance) came from\b", d):
        return "event.source_country"
    if _rx(r"\bsalary\b|\bemployer\b|\bwho paid\b|\bsource\b", d):
        return "event.source"
    if _rx(r"\bpayee(?:'s)? bank\b|\bbank of the payee\b|\b(?:receiving|recipient(?:'s)?|beneficiary(?:'s)?) bank\b|\bbank\b", d):
        return "event.beneficiary.bank" if _rx(r"\bbeneficiar", d) and not _rx(r"\bpayee\b", d) else "event.counterparty.bank"
    if _rx(r"\bpayee(?:'s)? name\b|\bname of the payee\b|\b(?:recipient|receiver)(?:'s)? name\b|\bname\b", d):
        return "event.beneficiary.name" if _rx(r"\bbeneficiar", d) and not _rx(r"\bpayee\b", d) else "event.counterparty.name"
    if _rx(r"\bpayee(?:'s)? account\b|\bpayee\b|\brecipient\b|\breceiving account\b|\bcounterparty\b", d):
        return "event.counterparty.account_id"
    if _rx(r"\bbeneficiar", d):
        return "event.beneficiary.account_id"
    if _rx(r"\bcard\b", d) and not _rx(r"\bcard payments?\b", d):
        return "event.card_id"
    if _rx(r"\bold device\b|\bprevious device\b", d):
        return "event.old_device_id"
    if _rx(r"\bdevice\b|\bphone\b|\bhandset\b", d):
        return "event.device_id"
    if _rx(r"\blog ?in\b.*\b(?:worked|succeeded|successful)\b|\bsuccess\b", d):
        return "event.success"
    if _rx(r"\bgeo\b|\bplace\b|\blocation\b|\bcity\b|\bdistrict\b|\bcitydistrict\b|\bwhere\b|\bmade (?:in|from)\b|\bfrom ⟦q|\bin ⟦q|\btown\b|\barea\b", d):
        return "event.geo"
    if _rx(r"\bamount\b|\bvalue\b|\bsize\b|\bsum\b|\bhow much\b|\bworth\b|\bfor ⟦q|\bpayment is\b|\btransfer is\b|\btaka\b", d):
        return "event.amount"
    if _rx(r"\bcustomer(?:'s)? (?:id|identifier|number)\b|\bcustomer is ⟦q", d):
        return "event.customer.id"
    if _rx(r"\baccount(?:'s)? (?:id|number)\b|\baccount\b", d) and is_str_value:
        return "event.account_id"
    if _rx(r"\btype\b|\bkind of event\b|\b(?:it|this|the event|the payment|the transaction|the money event) is an?\b", d):
        return "event.type"
    # Something the keyword table does not define (e.g. a "risk score"): it reads as missing.
    return _undefined("unknown", *re.findall(r"[a-z]+", d)[:6])


BOOLEAN_FACTS = {"txn.geo_is_home", "counterparty.is_new", "counterparty.confirmed_fraud", "event.success"}


def _enum_value(fact: str, word: str):
    w = re.sub(r"\s+", " ", word.strip().replace("_", " "))
    w = re.sub(r"^(?:an?|one of our) ", "", w)
    if fact == "event.customer.segment":
        w = re.sub(r" customers?$", "", w)
    if w == "point of sale":
        w = "pos"
    if fact == "event.rail":
        return RAILS.get(w)
    if fact == "event.entry_mode":
        return ENTRY.get(w)
    if fact == "event.customer.segment":
        for code, pat in SEGMENT_WORDS:
            if re.fullmatch(pat, w):
                return code
    if fact == "event.customer.age_band":
        return w if w in AGE_BANDS else None
    if fact == "event.verdict":
        return w.upper() if w in ("fraud", "legit") else None
    if fact == "event.type":
        for code, pat in EVENT_TYPE_WORDS:
            if re.fullmatch(pat, w):
                return code
    return None


def _implicit_enum(fact: str, d: str):
    """Value spoken in plain words without an operator ("sent by RTGS", "elderly customers")."""
    if fact == "event.rail":
        m = re.search(r"\b(npsb|beftn|rtgs|internal)\b", d)
        return RAILS[m.group(1)] if m else None
    if fact == "event.entry_mode":
        if _rx(r"\bonline\b", d):
            return "ONLINE"
        if _rx(r"\bpoint[- ]of[- ]sale\b|\bpos\b|\bin person\b", d):
            return "POS"
    if fact == "event.customer.segment":
        for code, pat in SEGMENT_WORDS:
            if _rx(r"\b(?:" + pat + r")\b", d):
                return code
    if fact == "event.customer.age_band":
        m = re.search(r"\b(18-25|26-35|36-45|46-59|60\+)", d)
        if m:
            return m.group(1)
        m = re.search(r"\b(18|26|36|46)\s*(?:to|-|and)\s*(25|35|45|59)\b", d)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        if _rx(r"\b60\b", d):
            return "60+"
    if fact == "event.type":
        for code, pat in EVENT_TYPE_WORDS:
            if _rx(r"\b(?:it is|this is|the event is|is|as)\s+(?:an?\s+)?(?:" + pat + r")\b", d):
                return code
    return None


_TYPE_AMOUNT_RE = re.compile(
    r"^(?P<pre>.*?)\b(?:it is|this is|the event is|the payment is|is|as)\s+an?\s+(?P<ev>" + _EVENT_WORDS + r")\s+(?:of|for|worth)\s+(?P<amt>.+)$")
_ELLIPTIC_RE = re.compile(
    r"^\s*(?:is\s+|was\s+)?(?:less than|more than|fewer than|greater than|at least|at most|no more than|no less than|-?\d+\b)")


def parse_leaf(leaf: str, ctx: Ctx) -> dict:
    node = _parse_leaf(leaf, ctx)
    if "fact" in node:
        ctx.last_fact = node["fact"]
    return node


def _parse_leaf(leaf: str, ctx: Ctx) -> dict:
    # "this is a bill payment of 5000 Taka or more" -> event type AND amount
    m = _TYPE_AMOUNT_RE.match(leaf.strip())
    if m and not _scan_ops(m.group("pre"), ctx, _OP_PATTERNS):
        ev = _enum_value("event.type", m.group("ev"))
        if ev is not None:
            amount = _parse_leaf("the amount is " + m.group("amt"), ctx)
            return {"all": [{"fact": "event.type", "op": "eq", "value": ev}, amount]}
    # elliptic comparison sharing the previous subject: "... is 1 or more and 4 or less"
    if _ELLIPTIC_RE.match(leaf) and ctx.last_fact and not _rx(r"[a-z]{3,}.*\b(?:is|was|are|were)\b", leaf.split(" ")[0]):
        words = re.findall(r"[a-z]+", re.sub(r"⟦[a-z]+⟧", " ", leaf))
        nouny = [w for w in words if w not in {"less", "than", "more", "fewer", "greater", "at", "least", "most", "no",
                                               "is", "was", "ormore", "orless", "minutes", "minute", "ago", "taka",
                                               "days", "day", "before", "this", "event", "one", "tonight", "or", "and"}]
        if not nouny:
            ops = _find_ops(" " + leaf + " ", ctx)
            if len(ops) == 1 and ops[0].op not in ("is_missing",) and not isinstance(ops[0].value, tuple):
                return {"fact": ctx.last_fact, "op": ops[0].op, "value": ops[0].value}
    return _parse_leaf_core(leaf, ctx)


def _parse_leaf_core(leaf: str, ctx: Ctx) -> dict:
    s = " " + leaf + " "
    # window ("in the 10 minutes before this one"); "less than 120 minutes before this event"
    # is a minutes-since value, not a window
    window = None
    for m in _WINDOW_RE.finditer(s):
        before = s[:m.start()]
        if re.search(r"(?:less than|more than|fewer than|greater than|at least|at most|no more than|no less than|exactly|than)\s*$", before):
            continue
        window = int(m.group(1) or m.group(2))
        s = s[:m.start()] + " WIN " + s[m.end():]
        break
    expanded = ctx.expand(s)
    include = False
    if _EXCL_RE.search(expanded):
        s = _EXCL_RE.sub(" ", s)
    elif _INCL_RE.search(expanded):
        include = True
        s = _INCL_RE.sub(" ", s)
    s = re.sub(r"\s,\s*(?=,|$|\s*$)", " ", s)

    # age band spoken as "aged 60 or more"
    age = re.search(r"\baged?\s+(?:band\s+)?(?:is\s+)?(60)\s+ormore\b|\baged?\s+(60)\s+(?:and|or)\s+(?:over|older|above)\b", s)

    ops = _find_ops(s, ctx)
    filters = set()
    # feature filter constants inside the description (10000+ device payments, <=100 card payments)
    if len(ops) > 1:
        keep = []
        for o in ops:
            if o.op == "gte" and o.value == 10000 and _rx(r"\bdevice\b", expanded):
                filters.add("big")
                continue
            if o.op == "lte" and o.value == 100 and _rx(r"\bcard\b", expanded):
                filters.add("small")
                continue
            keep.append(o)
        ops = keep
    if not filters:
        if _rx(r"\b(?:at least|of)\s+10000\b|\b10000(?:\s+taka)?\s+ormore\b", s) and _rx(r"\bdevice\b", expanded) and len(ops) >= 1 \
                and not (len(ops) == 1 and ops[0].value == 10000):
            filters.add("big")
        if _rx(r"\b(?:at most|no more than)\s+100\b|\b100(?:\s+taka)?\s+orless\b", s) and _rx(r"\bcard\b", expanded) \
                and not (len(ops) == 1 and ops[0].value == 100):
            filters.add("small")

    if len(ops) > 1:
        raise ParseError(f"several comparisons in one condition: {leaf!r}")
    opv = ops[0] if ops else None

    # classify on the whole clause (operator words such as "minutes ago" carry meaning)
    d = re.sub(r"\s+", " ", ctx.expand(s)).strip()
    value = opv.value if opv else None
    fact = classify(" " + d + " ", window, include, filters, value, ctx, opv.op if opv else None)

    if age and fact == "event.customer.age_band":
        return {"fact": fact, "op": "eq", "value": "60+"}
    if opv is not None and isinstance(opv.value, tuple) and opv.value[0] == "enum" and _enum_value(fact, opv.value[1]) is None:
        opv = None   # an enum word that does not fit the fact: read the clause as implicit

    if opv is None:
        if fact in BOOLEAN_FACTS:
            negated = _rx(r"\bnot\b|\bnever been confirmed\b", d) and fact != "counterparty.is_new"
            return {"fact": fact, "op": "eq", "value": not negated}
        ev = _implicit_enum(fact, d)
        if ev is not None:
            return {"fact": fact, "op": "eq", "value": ev}
        raise ParseError(f"no comparison in {leaf!r}")

    value = opv.value
    if isinstance(value, tuple) and value[0] == "enum":
        mapped = _enum_value(fact, value[1])
        if mapped is None:
            raise ParseError(f"unknown value word {value[1]!r} for {fact}")
        value = mapped
    elif isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, tuple) and v[0] == "enum":
                mv = _enum_value(fact, v[1])
                if mv is None:
                    raise ParseError(f"unknown list word {v[1]!r} for {fact}")
                out.append(mv)
            else:
                out.append(v)
        value = out
    if opv.op == "is_missing":
        return {"fact": fact, "op": "is_missing", "value": None}
    return {"fact": fact, "op": opv.op, "value": value}


# =============================================================================================
# Entry point
# =============================================================================================
def compile_text(text: str) -> dict:
    """Compile one rule text into {"when", "decision", "reason", "freeze", "stop"}."""
    if not isinstance(text, str) or not text.strip():
        raise ParseError("empty text")
    s, ctx = preprocess(text)
    outcome, cond_text = extract_outcome(s)
    # sentences: keep the ones that still carry a condition
    parts = []
    for sent in re.split(r"(?<!\d)\.(?!\d)|\?|!", cond_text):
        c = _clean(sent)
        c = re.sub(r"\b(?:once that matches|if so|in that case|in this case|otherwise do nothing)\b", " ", c)
        c = _clean(re.sub(r"\s+", " ", c))
        if _JUNK_RE.match(c):
            continue      # "when all four hold", "that holds", ...
        if c and re.search(r"[a-z0-9⟦]", c):
            parts.append(c)
    if not parts:
        raise ParseError("no condition found")
    nodes = []
    i = 0
    while i < len(parts):
        try:
            nodes.append(_Parser(parts[i], ctx).parse())
            i += 1
        except ParseError as e:
            # "Count the earlier card payments ... . If that count is 3 or more, ..."
            nxt = parts[i + 1] if i + 1 < len(parts) else None
            ref = re.compile(r"\b(?:that|this|the|said) (?:count|number|total|sum|figure|value|amount)\b|\bthat\b")
            if nxt is None or "no comparison" not in str(e) or not ref.search(nxt):
                raise
            desc = re.sub(r"^(?:count|take|compute|consider|look at|sum|add up|find)\s+", "", parts[i])
            noun = "the number of" if _rx(r"^count\b", parts[i]) else ("the total of" if _rx(r"^(?:sum|add up)\b", parts[i]) else "")
            parts[i + 1] = ref.sub(f"{noun} {desc}".strip(), nxt, count=1)
            i += 1
    when = nodes[0] if len(nodes) == 1 else {"all": _flatten("all", nodes)}
    return {"when": when, "decision": outcome.decision, "reason": outcome.reason,
            "freeze": outcome.freeze, "stop": outcome.stop}
