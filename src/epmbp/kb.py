"""Knowledge base loading: fact checklist and rule packs (YAML)."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .expr import check

PACKAGE_KB = Path(__file__).resolve().parent / "kb_data"
REPO_KB = Path(__file__).resolve().parents[2] / "kb"


def kb_root() -> Path:
    env = os.environ.get("EPMBP_KB")
    if env:
        return Path(env)
    return REPO_KB if REPO_KB.exists() else PACKAGE_KB


@dataclass
class FactSpec:
    key: str
    type: str
    question: str
    why: str = ""
    default: Any = None
    priority: int = 50
    options: list[str] = field(default_factory=list)
    applies: list[str] = field(default_factory=list)
    when: str | None = None


@dataclass
class Rule:
    id: str
    scope: str  # app | cube | dimension | member
    when: str
    then: dict[str, Any]
    statement: str = ""
    rationale: str = ""
    source: str = "practice"
    pack: str = ""
    enabled: bool = True
    log: bool = True  # member rules are summarized, not logged one by one
    facts: list[str] = field(default_factory=list)


def load_checklist(root: Path | None = None) -> list[FactSpec]:
    root = root or kb_root()
    data = yaml.safe_load((root / "checklists" / "facts.yaml").read_text())
    specs = []
    for f in data["facts"]:
        if f.get("when"):
            check(f["when"])
        specs.append(FactSpec(key=f["key"], type=f.get("type", "text"), question=f["question"],
                              why=f.get("why", ""), default=f.get("default"), priority=f.get("priority", 50),
                              options=f.get("options", []), applies=f.get("applies", []), when=f.get("when")))
    return specs


def load_rules(root: Path | None = None, extra_dirs: list[Path] | None = None) -> tuple[list[Rule], str]:
    """Load every *.yaml under kb/rules (sorted, so order is stable) plus any extra dirs.

    Returns the rules and a short version hash of their content, recorded in every run.
    """
    root = root or kb_root()
    files = sorted((root / "rules").glob("*.yaml"))
    for d in extra_dirs or []:
        if d.exists():
            files.extend(sorted(d.glob("*.yaml")))
    rules: list[Rule] = []
    h = hashlib.sha256()
    seen: set[str] = set()
    for path in files:
        raw = path.read_text()
        h.update(raw.encode())
        data = yaml.safe_load(raw) or {}
        for r in data.get("rules", []):
            if r["id"] in seen:
                # later files (house rules, workspace overrides) replace earlier rules with the same id
                rules = [x for x in rules if x.id != r["id"]]
            seen.add(r["id"])
            check(r["when"])
            rules.append(Rule(id=r["id"], scope=r.get("scope", data.get("scope", "app")), when=r["when"],
                              then=r.get("then", {}), statement=r.get("statement", ""),
                              rationale=r.get("rationale", ""), source=r.get("source", "practice"),
                              pack=path.stem, enabled=r.get("enabled", True), log=r.get("log", True),
                              facts=r.get("facts", [])))
    return rules, h.hexdigest()[:10]
