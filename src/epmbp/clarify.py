"""Stage 3: compare known facts with the checklist; ask the few questions that matter most.

Follows a loop: ask the top N gaps, take answers, re-run. Anything still unanswered when
the architect generates is filled with the checklist default and marked `assumed`, so
every decision that rests on it is flagged low-confidence in the output.
"""
from __future__ import annotations

from typing import Any

from .expr import evaluate
from .kb import FactSpec
from .model import Fact, FactSource, Question


def coerce(spec: FactSpec, value: Any) -> Any:
    if value is None:
        return None
    t = spec.type
    if t == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("y", "yes", "true", "1", "t")
    if t == "int":
        if isinstance(value, (int, float)):
            return int(value)
        s = str(value).lower().replace(",", "").strip()
        mult = 1
        for suf, m in (("k", 1_000), ("m", 1_000_000), ("b", 1_000_000_000)):
            if s.endswith(suf):
                s, mult = s[:-1], m
        return int(float(s) * mult)
    if t == "list":
        if isinstance(value, list):
            return value
        return [v.strip() for v in str(value).split(",") if v.strip()]
    if t == "choice" and spec.options:
        s = str(value).strip()
        for o in spec.options:
            if o.lower() == s.lower() or o.lower().startswith(s.lower()[:3]):
                return o
        return s
    return value


def validate_answer(spec: FactSpec | None, value: Any) -> tuple[bool, Any, str]:
    """Check one answer against its checklist entry. Returns (ok, coerced value, message)."""
    if spec is None:
        return True, value, ""
    raw = str(value).strip()
    if spec.type == "bool" and raw.lower() not in ("y", "yes", "true", "1", "t", "n", "no", "false", "0", "f") \
            and not isinstance(value, bool):
        return False, None, f"{spec.key}: answer yes or no"
    if spec.type == "int":
        try:
            v = coerce(spec, value)
        except (ValueError, TypeError):
            return False, None, f"{spec.key}: answer with a number (e.g. 400, 2k, 1.5m)"
        if v < 0:
            return False, None, f"{spec.key}: must not be negative"
        return True, v, ""
    if spec.type == "choice" and spec.options:
        v = coerce(spec, value)
        if v not in spec.options:
            return False, None, f"{spec.key}: choose one of {', '.join(spec.options)}"
        return True, v, ""
    if spec.key == "reporting_currency" and not (len(raw) == 3 and raw.isalpha()):
        return False, None, "reporting_currency: use a 3-letter currency code such as USD"
    v = coerce(spec, value)
    if spec.key == "reporting_currency":
        v = raw.upper()
    if spec.key == "currencies":
        v = [c.upper() for c in v]
    return True, v, ""


def _applies(spec: FactSpec, facts: dict[str, Fact]) -> bool:
    platform = facts["platform"].value if "platform" in facts else None
    if spec.applies and platform and platform not in spec.applies:
        return False
    if spec.when:
        names = {k: f.value for k, f in facts.items()}
        return bool(evaluate(spec.when, names))
    return True


def open_questions(facts: dict[str, Fact], checklist: list[FactSpec], limit: int | None = 5) -> list[Question]:
    """Facts that are missing or only assumed, highest priority first."""
    qs = []
    for spec in sorted(checklist, key=lambda s: s.priority):
        f = facts.get(spec.key)
        if f is not None and f.source != FactSource.assumed:
            continue
        if not _applies(spec, facts):
            continue
        qs.append(Question(key=spec.key, question=spec.question, why=spec.why, default=spec.default,
                           priority=spec.priority, options=spec.options))
    return qs if limit is None else qs[:limit]


def apply_answers(facts: dict[str, Fact], answers: dict[str, Any], checklist: list[FactSpec]) -> None:
    specs = {s.key: s for s in checklist}
    for k, v in answers.items():
        if v is None or v == "":
            continue
        ok, val, _ = validate_answer(specs.get(k), v)
        if not ok:
            continue  # invalid stored answers are ignored (the question stays open)
        prev = facts.get(k)
        note = f"answer replaced extracted value {prev.value!r}" if prev and prev.source == FactSource.extracted \
            and prev.value != val else ""
        facts[k] = Fact(key=k, value=val, source=FactSource.answered,
                        sentence_ids=prev.sentence_ids if prev else [], note=note)


def fill_defaults(facts: dict[str, Fact], checklist: list[FactSpec]) -> list[str]:
    """Fill every remaining gap with its default; returns the keys that were assumed."""
    assumed = []

    def derive_mc() -> None:
        cur = facts.get("currencies")
        if cur is not None and "multicurrency" not in facts:
            facts["multicurrency"] = Fact(key="multicurrency", value=len(cur.value or []) > 1,
                                          source=FactSource.derived)

    derive_mc()
    for spec in sorted(checklist, key=lambda s: s.priority):
        if spec.key not in facts and _applies(spec, facts):
            facts[spec.key] = Fact(key=spec.key, value=spec.default, source=FactSource.assumed,
                                   note="checklist default; confirm with client")
            assumed.append(spec.key)
        derive_mc()
    return assumed
