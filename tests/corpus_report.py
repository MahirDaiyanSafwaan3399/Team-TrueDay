"""Print corpus failures compactly: python tests/corpus_report.py [corpus.json]"""
import json, sys
sys.path.insert(0, "."); sys.path.insert(0, "tests")
from nightwatch.rule_parser import compile_text
from test_parser import _norm, _undef
path = sys.argv[1] if len(sys.argv) > 1 else "tests/corpus_independent.json"
cases = json.load(open(path, encoding="utf-8"))
bad = 0
for i, c in enumerate(cases):
    exp = _norm(_undef(c["expected"]))
    try:
        got = _norm(compile_text(c["text"]))
    except Exception as e:
        got = f"ERROR {e}"
    if got != exp:
        bad += 1
        print(f"#{i} {c['text']}\n   GOT {json.dumps(got, ensure_ascii=False)}\n   EXP {json.dumps(exp, ensure_ascii=False)}\n")
print(f"{len(cases)-bad}/{len(cases)} pass")
