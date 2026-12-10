"""Rules engine: evaluates YAML rule packs and records a decision for every rule that fires."""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from typing import Any, Callable

from .expr import evaluate
from .kb import Rule
from .model import AppModel, Dimension, Member


def _names_in(expr: str) -> set[str]:
    return {n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)}


def _fmt(template: str, names: dict[str, Any]) -> str:
    def repl(m: re.Match) -> str:
        v = names.get(m.group(1))
        if isinstance(v, list):
            return ", ".join(map(str, v)) if v else "(none)"
        return "(not set)" if v is None else str(v)

    return re.sub(r"\{(\w+)\}", repl, template)


class RulesEngine:
    def __init__(self, rules: list[Rule], disabled: set[str] | None = None):
        self.disabled = disabled or set()
        self.rules = [r for r in rules if r.enabled and r.id not in self.disabled]
        self.fired: dict[str, int] = defaultdict(int)

    def by_scope(self, scope: str) -> list[Rule]:
        return [r for r in self.rules if r.scope == scope]

    # ------------------------------------------------------------------ app scope
    def run_app(self, model: AppModel, design: dict[str, Any]) -> dict[str, Any]:
        for rule in self.by_scope("app"):
            names = self._names(model, design)
            if not evaluate(rule.when, names):
                continue
            design.update(rule.then)
            names.update(rule.then)
            self.fired[rule.id] += 1
            fact_keys = sorted((_names_in(rule.when) | set(rule.facts)) & set(model.facts))
            model.add_decision(_fmt(rule.statement or f"{rule.id}: {rule.then}", names), rule.id,
                               rationale=rule.rationale, source=rule.source, fact_keys=fact_keys,
                               confidence=self._confidence(model, rule.when, names))
        return design

    # ------------------------------------------------------------------ dimension scope
    def run_dimensions(self, model: AppModel, design: dict[str, Any]) -> None:
        """One decision per rule, naming every dimension it applied to (unless the statement
        needs per-dimension values such as {stored_members})."""
        for rule in self.by_scope("dimension"):
            hits: list = []
            for d in model.dimensions:
                names = self._names(model, design)
                names.update(dim_name=d.name, dim_type=d.type.value, stored_members=d.stored_count(),
                             is_custom=d.type.value in ("generic", "entity"), density=d.density)
                if not evaluate(rule.when, names):
                    continue
                self.fired[rule.id] += 1
                for k, v in rule.then.items():
                    if k == "note":
                        d.notes.append(v)
                    else:
                        setattr(d, k, v)
                hits.append((d, names))
            if not hits:
                continue
            fact_keys = sorted((_names_in(rule.when) | set(rule.facts)) & set(model.facts))
            conf = "low" if any(self._confidence(model, rule.when, n) == "low" for _, n in hits) else "high"
            per_dim = bool(set(re.findall(r"\{(\w+)\}", rule.statement)) - {"dim_name"})
            groups = [[h] for h in hits] if per_dim else [hits]
            for g in groups:
                names = dict(g[0][1])
                names["dim_name"] = ", ".join(d.name for d, _ in g)
                reqs = sorted({r for d, _ in g for r in d.requirement_ids})
                dec = model.add_decision(_fmt(rule.statement, names), rule.id, rationale=rule.rationale,
                                         source=rule.source, fact_keys=fact_keys, requirement_ids=reqs,
                                         confidence=conf)
                for d, _ in g:
                    d.decision_ids.append(dec.id)

    # ------------------------------------------------------------------ member scope
    def run_members(self, model: AppModel, design: dict[str, Any],
                    member_extra: Callable[[Dimension, Member], dict[str, Any]]) -> None:
        member_rules = self.by_scope("member")
        counts: dict[str, int] = defaultdict(int)
        base = self._names(model, design)
        for d in model.dimensions:
            parents = {m.parent for m in d.members}
            for m in d.members:
                for rule in member_rules:
                    names = dict(base)
                    names.update(dim_name=d.name, dim_type=d.type.value, density=d.density, name=m.name,
                                 is_leaf=m.name not in parents, is_root=m.parent is None,
                                 account_type=m.account_type, data_storage=m.data_storage)
                    names.update(member_extra(d, m))
                    if evaluate(rule.when, names):
                        for k, v in rule.then.items():
                            setattr(m, k, v)
                        counts[rule.id] += 1
        for rule in member_rules:
            if counts[rule.id]:
                self.fired[rule.id] += counts[rule.id]
                model.add_decision(f"{rule.statement} ({counts[rule.id]} members)", rule.id,
                                   rationale=rule.rationale, source=rule.source)

    @staticmethod
    def _confidence(model: AppModel, when: str, names: dict[str, Any]) -> str:
        """Low only if the rule would not fire without the facts that are just checklist defaults."""
        assumed = {k for k, f in model.facts.items() if f.source.value == "assumed"}
        if not assumed & _names_in(when):
            return "high"
        robust = dict(names)
        for k in assumed:
            robust[k] = None
        return "high" if evaluate(when, robust) else "low"

    @staticmethod
    def _names(model: AppModel, design: dict[str, Any]) -> dict[str, Any]:
        names = {k: f.value for k, f in model.facts.items()}
        names.update(design)
        return names
