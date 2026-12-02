#!/usr/bin/env python3
"""The requirements check (digest/fit.py), with the model call stubbed out.

What must hold no matter what the model says: a junk reply is "unjudged", not a
verdict; "partial" can never reach Best matches; "no" is hidden; and if every
call fails the digest falls back to plain scoring instead of hiding everything.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("JOB_IGNORE_PROFILE", "1")
sys.path.insert(0, os.path.dirname(HERE))

from digest import fit as FIT          # noqa: E402
from harness import case, equal, main  # noqa: E402


def _run(verdicts, items):
    """apply_fit with judge() returning canned verdicts, keyed by title."""
    judge, bg, prov = FIT.judge, FIT.RESUME.get("background"), FIT.llm.provider
    FIT.judge = lambda it: verdicts.get(it["title"])
    FIT.RESUME["background"] = "two years of product"
    FIT.llm.provider = lambda: "anthropic"
    try:
        return FIT.apply_fit(items, 74)
    finally:
        FIT.judge, FIT.llm.provider = judge, prov
        FIT.RESUME["background"] = bg


@case
def test_parse_verdict_rejects_junk():
    equal(FIT.parse_verdict('{"verdict": "Partial", "missing": "B2B API", "match": "0-1"}'),
          {"verdict": "partial", "missing": "B2B API", "match": "0-1"})
    equal(FIT.parse_verdict('Sure! {"verdict": "maybe"}'), None, "unknown verdict")
    equal(FIT.parse_verdict("no json here"), None, "no json")


@case
def test_partial_is_capped_and_no_is_hidden():
    items = [{"title": "A", "q": 95}, {"title": "B", "q": 95}, {"title": "C", "q": 90},
             {"title": "D", "q": 80, "source": "X/Grok"}]
    kept, hidden, err = _run({"A": {"verdict": "fits", "missing": "", "match": "x"},
                              "B": {"verdict": "partial", "missing": "y", "match": "x"},
                              "C": {"verdict": "no", "missing": "z", "match": ""}}, items)
    equal([(i["title"], i["q"]) for i in kept], [("A", 95), ("B", 74), ("D", 80)])
    equal([i["title"] for i in hidden], ["C"])
    equal(err, "")


@case
def test_every_call_failing_falls_back_instead_of_hiding():
    items = [{"title": "A", "q": 95}, {"title": "B", "q": 60}]
    kept, hidden, err = _run({}, items)
    equal([i["q"] for i in kept], [95, 60])
    equal((hidden, err), ([], "every check failed"))


if __name__ == "__main__":
    main("fit")
