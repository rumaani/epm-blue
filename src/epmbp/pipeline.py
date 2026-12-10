"""Runs the seven stages: ingest, extract, clarify, decide, model, validate, generate."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .builder import build
from .clarify import apply_answers, fill_defaults, open_questions
from .extract.heuristic import extract
from .extract.llm_extract import extract_llm
from .ingest import Redactor, split_sentences
from .kb import load_checklist, load_rules
from .llm import LLM, LLMConfig
from .model import AppModel, Engagement, Question, Sentence
from .rules import RulesEngine
from .validate import validate


@dataclass
class RunInputs:
    texts: list[tuple[str, str]]  # (source name, text)
    answers: dict[str, Any] = field(default_factory=dict)
    client_alias: str = "client"
    llm: LLMConfig = field(default_factory=LLMConfig)
    redact_terms: dict[str, str] | list[str] | None = None
    overrides: dict[str, Any] = field(default_factory=dict)  # design values forced by the architect
    disabled_rules: list[str] = field(default_factory=list)
    extra_rule_dirs: list[Path] = field(default_factory=list)
    as_of: str | None = None


@dataclass
class RunResult:
    model: AppModel
    design: dict[str, Any]
    questions: list[Question]
    log: list[str]


def analyze(inp: RunInputs, log_dir: Path | None = None, question_limit: int | None = 5) -> tuple[AppModel, list[str]]:
    """Stages 1-3 only: what we know and what to ask next. Cheap; used by the question loop."""
    log: list[str] = []
    checklist = load_checklist()
    sentences: list[Sentence] = []
    for name, text in inp.texts:
        sentences.extend(split_sentences(text, source=name, start=len(sentences) + 1))
    ex = extract(sentences)
    llm = LLM(inp.llm, log_path=(log_dir / "llm_log.jsonl") if log_dir else None)
    if llm.enabled:
        red = Redactor(inp.redact_terms)
        safe = [Sentence(id=s.id, text=red.redact(s.text), source=s.source) for s in sentences]
        dropped: list[str] = []
        ex = extract_llm(llm, safe, checklist, ex, dropped)
        for r in ex.requirements:
            r.text = red.restore(r.text)
        for f in ex.facts.values():
            if isinstance(f.value, str):
                f.value = red.restore(f.value)
        log.extend(dropped)
    eng = Engagement(client_alias=inp.client_alias, sources=[n for n, _ in inp.texts],
                     llm=f"{inp.llm.provider}:{inp.llm.model}" if llm.enabled else "heuristic")
    if inp.as_of:
        eng.as_of = inp.as_of
    model = AppModel(engagement=eng, sentences=sentences, requirements=ex.requirements, facts=ex.facts)
    apply_answers(model.facts, inp.answers, checklist)
    model.questions = open_questions(model.facts, checklist, limit=question_limit)
    log.append(f"{len(sentences)} sentences, {len(model.requirements)} requirements, {len(model.facts)} facts, "
               f"{len(model.questions)} open questions")
    return model, log


def run(inp: RunInputs, log_dir: Path | None = None) -> RunResult:
    t0 = time.time()
    model, log = analyze(inp, log_dir, question_limit=None)
    checklist = load_checklist()
    all_open = list(model.questions)
    assumed = fill_defaults(model.facts, checklist)
    if assumed:
        log.append(f"assumed defaults for: {', '.join(assumed)}")
    rules, version = load_rules(extra_dirs=inp.extra_rule_dirs)
    model.engagement.rule_pack_version = version
    engine = RulesEngine(rules, disabled=set(inp.disabled_rules))
    design = build(model, engine, inp.overrides)
    validate(model)
    model.questions = all_open
    log.append(f"rules fired: {len(engine.fired)} of {len(engine.rules)}; decisions: {len(model.decisions)}; "
               f"findings: {len(model.errors())} errors, "
               f"{sum(1 for f in model.findings if f.level == 'warning')} warnings; {time.time() - t0:.2f}s")
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "run_log.json").write_text(json.dumps({
            "tool_version": __version__, "rule_pack_version": version, "llm": model.engagement.llm,
            "as_of": model.engagement.as_of, "sources": model.engagement.sources,
            "disabled_rules": inp.disabled_rules, "overrides": inp.overrides,
            "rules_fired": dict(engine.fired), "log": log}, indent=2))
    return RunResult(model=model, design=design, questions=all_open, log=log)
