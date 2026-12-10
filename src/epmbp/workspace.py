"""Engagement workspaces: one folder per client that keeps context between sessions.

engagements/<alias>/
  engagement.yaml   client alias, LLM provider, redaction terms
  inputs/           requirement texts (.txt, .md, .docx); every run reads all of them
  answers.yaml      confirmed facts (answers to questions); survives across runs
  overrides.yaml    architect steering: force design values, disable rules, add rules
  rules/            optional engagement-only rule packs (same format as kb/rules)
  runs/<yyyymmdd>-v<n>/   output packs, never overwritten
"""
from __future__ import annotations

import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .ingest import read_text_file
from .llm import LLMConfig
from .pipeline import RunInputs

TEXT_SUFFIXES = {".txt", ".md", ".docx", ".text"}

OVERRIDES_TEMPLATE = """# Architect steering for this engagement. Everything here is recorded as a decision in the output.
#
# set: force design values (wins over any rule), e.g.
#   reporting_cube: false
#   primary_storage: BSO
set: {}
#
# disable: rule ids to switch off for this client, e.g. [PLAT-EP-004]
disable: []
#
# Engagement-only rules go in ./rules/*.yaml (same format as kb/rules).
"""


class Workspace:
    def __init__(self, path: Path):
        self.path = Path(path)

    # ------------------------------------------------------------------ create / load
    @classmethod
    def init(cls, path: Path, client_alias: str | None = None, llm: str = "heuristic") -> "Workspace":
        ws = cls(path)
        (ws.path / "inputs").mkdir(parents=True, exist_ok=True)
        (ws.path / "runs").mkdir(exist_ok=True)
        (ws.path / "rules").mkdir(exist_ok=True)
        if not ws.config_file.exists():
            ws.config_file.write_text(yaml.safe_dump({
                "client_alias": client_alias or ws.path.name,
                "llm": {"provider": llm, "model": ""},
                "redact": [],
            }, sort_keys=False) + "# redact: client names/terms replaced before any LLM call, e.g. [Acme, Project Falcon]\n")
        if not ws.answers_file.exists():
            ws.answers_file.write_text("# Confirmed facts. Edit freely; every run reads this file.\n{}\n")
        if not ws.overrides_file.exists():
            ws.overrides_file.write_text(OVERRIDES_TEMPLATE)
        return ws

    @property
    def config_file(self) -> Path:
        return self.path / "engagement.yaml"

    @property
    def answers_file(self) -> Path:
        return self.path / "answers.yaml"

    @property
    def overrides_file(self) -> Path:
        return self.path / "overrides.yaml"

    def exists(self) -> bool:
        return self.config_file.exists()

    def config(self) -> dict[str, Any]:
        return yaml.safe_load(self.config_file.read_text()) or {}

    def answers(self) -> dict[str, Any]:
        return yaml.safe_load(self.answers_file.read_text()) or {}

    def overrides(self) -> dict[str, Any]:
        return yaml.safe_load(self.overrides_file.read_text()) or {}

    # ------------------------------------------------------------------ inputs
    def add_input(self, src: Path | None = None, text: str | None = None, name: str | None = None) -> Path:
        inputs = self.path / "inputs"
        inputs.mkdir(parents=True, exist_ok=True)
        if src is not None:
            dest = inputs / src.name
            shutil.copyfile(src, dest)
            return dest
        n = len(list(inputs.iterdir())) + 1
        dest = inputs / (name or f"pasted-{n:02d}.txt")
        dest.write_text(text or "", encoding="utf-8")
        return dest

    def input_files(self) -> list[Path]:
        return sorted(p for p in (self.path / "inputs").glob("*") if p.suffix.lower() in TEXT_SUFFIXES)

    def texts(self) -> list[tuple[str, str]]:
        return [(p.name, read_text_file(p)) for p in self.input_files()]

    # ------------------------------------------------------------------ answers
    def save_answers(self, new: dict[str, Any]) -> dict[str, Any]:
        """Validate and store answers. Raises ValueError listing every invalid answer (nothing saved)."""
        from .clarify import validate_answer
        from .kb import load_checklist

        specs = {s.key: s for s in load_checklist()}
        clean, errors = {}, []
        for k, v in new.items():
            if v in (None, ""):
                continue
            ok, val, msg = validate_answer(specs.get(k), v)
            if ok:
                clean[k] = val
            else:
                errors.append(msg)
        if errors:
            raise ValueError("; ".join(errors))
        cur = self.answers()
        cur.update(clean)
        self.answers_file.write_text("# Confirmed facts. Edit freely; every run reads this file.\n"
                                     + yaml.safe_dump(cur, sort_keys=True))
        return cur

    # ------------------------------------------------------------------ runs
    def run_inputs(self, llm_override: str | None = None) -> RunInputs:
        cfg = self.config()
        llm_cfg = cfg.get("llm", {}) or {}
        ov = self.overrides()
        return RunInputs(
            texts=self.texts(), answers=self.answers(), client_alias=cfg.get("client_alias", self.path.name),
            llm=LLMConfig.from_env(llm_override or llm_cfg.get("provider"), llm_cfg.get("model") or None),
            redact_terms=cfg.get("redact") or None, overrides=ov.get("set") or {},
            disabled_rules=ov.get("disable") or [], extra_rule_dirs=[self.path / "rules"],
        )

    def next_run_dir(self) -> Path:
        runs = self.path / "runs"
        runs.mkdir(exist_ok=True)
        stamp = date.today().strftime("%Y%m%d")
        n = 1
        for p in runs.glob(f"{stamp}-v*"):
            m = re.match(rf"{stamp}-v(\d+)$", p.name)
            if m:
                n = max(n, int(m.group(1)) + 1)
        d = runs / f"{stamp}-v{n}"
        d.mkdir()
        return d

    def latest_run(self) -> Path | None:
        runs = sorted((self.path / "runs").glob("*-v*"), key=lambda p: (p.name.split("-v")[0],
                                                                         int(p.name.split("-v")[1])))
        return runs[-1] if runs else None
