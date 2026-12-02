"""Does this role's REQUIREMENTS fit who you actually are? One LLM call per posting.

Keyword overlap cannot read "2+ years owning a B2B API platform" or "background
in investment banking" against a resume, so it scored those roles as fits. This
asks a model to do the one thing keywords cannot: compare the requirements block
with a short written summary of your background (`background` in the compiled
profile) and say plainly what you would be missing.

Verdicts cap the score rather than replace it: the years bar and keyword tiebreak
still rank, the judgment only decides how high a posting may go.
    fits     -> unchanged
    partial  -> at most "Worth a look"
    no       -> hidden (counted in the header)

Failure of any kind (no key, no background, API error, unparseable reply) leaves
the posting unjudged and scored exactly as before, so the digest never breaks on
this step.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import llm
from .scoring import requirements_block
from .settings import RESUME

# Cost: only the postings already headed for the email are judged (at most
# MAX_ITEMS + MAX_ITEMS_REST), each exactly once — the caller marks hidden ones
# seen too, so a rejected posting is never paid for twice.
FIT_WORKERS = int(os.environ.get("JOB_FIT_WORKERS", "4"))
FIT_ENABLED = os.environ.get("JOB_FIT_CHECK", "1").lower() not in ("0", "false", "no")

PROMPT = """You screen job postings for one candidate. Be critical: the candidate's time is \
better spent on fewer roles they can actually win.

CANDIDATE BACKGROUND:
{background}

ROLE: {title} at {company}
REQUIREMENTS (from the posting):
{reqs}

Judge only the HARD requirements: what the role demands to be considered (years of a \
specific kind of experience, a specific background, domain, degree, technical depth). \
Ignore nice-to-haves and generic traits. A line that de-emphasizes a skill ("not where \
you'll spend most of your time") still means it is needed.

verdict:
  "fits"    - the candidate meets every hard requirement, or misses only something minor
  "partial" - credible, but misses one hard requirement a hiring manager would notice
  "no"      - misses a core requirement (different background, far more depth, wrong field)

Return ONLY JSON, no prose:
{{"verdict": "fits|partial|no", "missing": "<the biggest unmet hard requirement, <=12 words, \
empty if none>", "match": "<the candidate's strongest match to this role, <=12 words>"}}"""


def _model():
    # Sonnet by default on Anthropic. Measured 2026-12-02 on 10 live postings
    # against Haiku 5.5: same verdict on 9, Sonnet the stricter on the 10th, at
    # ~$0.004 a posting (Haiku ~$0.0004). FIT_MODEL=claude-haiku-5-5 to save.
    # Never send a Claude model name to OpenAI.
    return os.environ.get("FIT_MODEL") or (
        "claude-sonnet-5-5" if llm.provider() == "anthropic" else None)


def parse_verdict(text):
    """{"verdict","missing","match"} from a model reply, or None if unusable."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except Exception:
        return None
    v = str(d.get("verdict", "")).strip().lower()
    if v not in ("fits", "partial", "no"):
        return None
    return {"verdict": v,
            "missing": str(d.get("missing") or "").strip(),
            "match": str(d.get("match") or "").strip()}


def judge(item):
    prompt = PROMPT.format(background=RESUME.get("background", ""),
                           title=item.get("title", ""), company=item.get("company", ""),
                           reqs=requirements_block(item.get("content", ""))[:2500])
    try:
        # Thinking spends max_tokens before the answer: 300 left Sonnet 5.5 with
        # an empty reply. Medium effort measured ~80-300 output tokens a posting.
        return parse_verdict(llm.research(prompt, max_tokens=2000, web_search=False,
                                          timeout=90, model=_model(),
                                          effort=os.environ.get("FIT_EFFORT", "medium")))
    except Exception as e:
        print(f"[fit] {item.get('company')} / {item.get('title')}: {e}")
        return None


def apply_fit(items, cap):
    """Judge every item in place. Returns (kept, hidden, error).

    `cap` is the score a "partial" may not exceed (just under Best matches).
    `error` is a short reason when the step did not run at all, for the banner.
    """
    if not FIT_ENABLED:
        return items, [], ""
    if not RESUME.get("background"):
        return items, [], "no background in profile"
    if not llm.provider():
        return items, [], "no LLM key"
    # X/Grok leads are a few sentences of summary with no requirements to judge.
    with ThreadPoolExecutor(max_workers=FIT_WORKERS) as ex:
        verdicts = list(ex.map(
            lambda it: None if it.get("source") == "X/Grok" else judge(it), items))
    if any(it.get("source") != "X/Grok" for it in items) and not any(verdicts):
        return items, [], "every check failed"
    kept, hidden = [], []
    for it, v in zip(items, verdicts):
        if v:
            it["fit"] = v
            if v["verdict"] == "no":
                hidden.append(it)
                continue
            if v["verdict"] == "partial":
                it["q"] = min(it["q"], cap)
        kept.append(it)
    print(f"[fit] judged {sum(1 for v in verdicts if v)}/{len(items)}: "
          f"{sum(1 for v in verdicts if v and v['verdict'] == 'fits')} fit, "
          f"{sum(1 for v in verdicts if v and v['verdict'] == 'partial')} partial, "
          f"{len(hidden)} hidden")
    return kept, hidden, ""
