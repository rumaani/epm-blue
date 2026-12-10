"""Stage 2 (LLM): atomic requirements and facts, merged over the offline extraction.

Guardrails:
- every requirement and fact must cite sentence ids that exist, or it is dropped;
- only fact keys from the checklist (plus a few extras) are accepted;
- numbers must appear in a cited sentence, and dimension names must be supported by the text,
  so the model cannot invent client facts. Dropped items are listed in the run log.
"""
from __future__ import annotations

import json
import re

from ..kb import FactSpec
from ..llm import LLM, LLMError
from ..model import Fact, FactSource, Requirement, Sentence
from .heuristic import CATEGORY_PATTERNS, DIM_SYNONYMS, Extraction

PROMPT_VERSION = "extract-v1"
EXTRA_KEYS = {"rolling_forecast": "bool", "multicurrency": "bool", "entity_levels": "list", "scenarios": "list",
              "count_product": "int", "count_customer": "int", "count_project": "int", "count_employee": "int",
              "driver_based": "bool", "intercompany": "bool", "spreading": "bool", "seeding": "bool",
              "performance_target": "text", "adhoc_analysis": "bool", "approval_by": "text",
              "essbase_version": "text"}

SYSTEM = """You are an Oracle EPM architect's requirements analyst. You read client requirement text
and return ONLY JSON. You never invent facts: every item must cite the sentence ids it comes from,
and anything not stated in the text is left out (the architect will ask about it)."""


def build_prompt(sentences: list[Sentence], checklist: list[FactSpec]) -> str:
    keys = {s.key: f"{s.type}: {s.question}" for s in checklist}
    keys.update({k: t for k, t in EXTRA_KEYS.items() if k not in keys})
    numbered = "\n".join(f"{s.id}: {s.text}" for s in sentences)
    return f"""Requirement text, one sentence per line with its id:
{numbered}

Return JSON with exactly this shape:
{{"requirements": [{{"text": "one atomic requirement in plain words", "categories": [...],
                     "sentence_ids": ["S-001"], "priority": "must|should|could"}}],
  "facts": [{{"key": "<fact key>", "value": <value>, "sentence_ids": ["S-001"]}}]}}

Categories allowed: {sorted(CATEGORY_PATTERNS)}.
Split compound sentences into separate atomic requirements. Ignore sentences that are only context.
Fact keys allowed (type: meaning):
{json.dumps(keys, indent=1)}
For custom_dimensions use names from {sorted(DIM_SYNONYMS)} where they fit (cost centers and departments
are Entity); otherwise a short singular noun from the text. Values for platform: "epbcs" or "essbase".
"""


def extract_llm(llm: LLM, sentences: list[Sentence], checklist: list[FactSpec], base: Extraction,
                dropped: list[str]) -> Extraction:
    try:
        data = llm.complete_json(SYSTEM, build_prompt(sentences, checklist), PROMPT_VERSION)
    except LLMError as e:
        dropped.append(f"LLM extraction failed, offline extraction used: {e}")
        return base
    by_id = {s.id: s for s in sentences}
    allowed = {s.key: s.type for s in checklist} | EXTRA_KEYS

    reqs: list[Requirement] = []
    for i, r in enumerate(data.get("requirements", []), 1):
        sids = [x for x in r.get("sentence_ids", []) if x in by_id]
        if not sids or not r.get("text"):
            dropped.append(f"requirement without valid sentence ids: {r.get('text', '')[:80]}")
            continue
        cats = [c for c in r.get("categories", []) if c in CATEGORY_PATTERNS] or ["general"]
        reqs.append(Requirement(id=f"R-{i:03d}", text=r["text"], categories=cats, source_sentence_ids=sids,
                                priority=r.get("priority", "should")))
    if reqs:
        base.requirements = reqs

    for f in data.get("facts", []):
        key, val = f.get("key"), f.get("value")
        sids = [x for x in f.get("sentence_ids", []) if x in by_id]
        if key not in allowed or not sids or val in (None, "", []):
            dropped.append(f"fact rejected (unknown key or no citation): {key}={val!r}")
            continue
        cited = " ".join(by_id[s].text for s in sids)
        if allowed[key] == "int":
            try:
                n = int(float(str(val).replace(",", "")))
            except ValueError:
                dropped.append(f"fact rejected (not a number): {key}={val!r}")
                continue
            digits = re.findall(r"\d[\d,]*(?:\.\d+)?", cited)
            nums = {int(float(d.replace(",", ""))) for d in digits}
            if not any(n == x or n == x * 1000 or n == x * 1_000_000 or n == x * 1_000_000_000 for x in nums):
                dropped.append(f"fact rejected (number not in cited text): {key}={val!r}")
                continue
            val = n
        if key == "custom_dimensions":
            kept = []
            for name in (val if isinstance(val, list) else [val]):
                pats = DIM_SYNONYMS.get(name, ([re.escape(str(name).lower())], ""))[0]
                if any(re.search(r"\b" + p + r"\b", cited.lower()) for p in pats):
                    kept.append(name)
                else:
                    dropped.append(f"dimension rejected (not supported by cited text): {name}")
            if not kept:
                continue
            val = kept
        existing = base.facts.get(key)
        if existing and isinstance(existing.value, list) and isinstance(val, list):
            for v in val:
                if v not in existing.value:
                    existing.value.append(v)
            existing.sentence_ids = sorted(set(existing.sentence_ids + sids))
        else:
            note = "" if not existing or existing.value == val else f"LLM value; offline extraction had {existing.value!r}"
            base.facts[key] = Fact(key=key, value=val, source=FactSource.extracted, sentence_ids=sids, note=note)
    return base
