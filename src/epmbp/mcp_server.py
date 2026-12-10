"""MCP server: the same pipeline as MCP tools, so Claude Desktop or any MCP client can drive it.

Claude Desktop config (claude_desktop_config.json):
  "epm-blueprint": {"command": "epmbp", "args": ["mcp", "--root", "/path/to/engagements"]}
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .workspace import Workspace

ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,40}$")
INSTRUCTIONS = """EPM Blueprint Generator. Turns client requirement text into an Essbase or EPBCS design pack.
Workflow: create_engagement -> add_requirements (verbatim client text) -> get_questions -> ask the user,
then answer_questions -> repeat until few gaps remain -> generate_blueprint. Never invent answers to
questions: ask the user. Unanswered questions fall back to defaults that are flagged as assumed."""


def _server_class():
    try:  # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer

        return MCPServer
    except ImportError:  # 1.x
        from mcp.server.fastmcp import FastMCP

        return FastMCP


def build_server(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    srv = _server_class()(name="epm-blueprint", instructions=INSTRUCTIONS)

    def ws(alias: str) -> Workspace:
        if not ALIAS.match(alias):
            raise ValueError("engagement names use letters, digits, - and _ (max 41)")
        w = Workspace(root / alias)
        if not w.exists():
            raise ValueError(f"no engagement {alias!r}; create it with create_engagement")
        return w

    @srv.tool()
    def list_engagements() -> list[str]:
        """List engagement workspaces."""
        return sorted(p.name for p in root.iterdir() if Workspace(p).exists())

    @srv.tool()
    def create_engagement(alias: str, client: str = "") -> str:
        """Create an engagement workspace. alias: short folder name, e.g. 'acme-fpa'."""
        if not ALIAS.match(alias):
            raise ValueError("alias uses letters, digits, - and _")
        Workspace.init(root / alias, client or alias)
        return f"created {alias}"

    @srv.tool()
    def add_requirements(alias: str, text: str, name: str = "") -> str:
        """Add the client's requirement text, verbatim, to an engagement."""
        p = ws(alias).add_input(text=text, name=(name + ".txt") if name and ALIAS.match(name) else None)
        return f"added {p.name}"

    @srv.tool()
    def get_questions(alias: str, limit: int = 5) -> dict[str, Any]:
        """The most important open questions (missing facts) and what is already known."""
        from .pipeline import analyze

        w = ws(alias)
        model, log = analyze(w.run_inputs(), log_dir=w.path / "logs", question_limit=limit)
        return {"summary": log[-1],
                "questions": [{"key": q.key, "question": q.question, "why": q.why, "default": q.default,
                               "options": q.options} for q in model.questions],
                "known_facts": {k: f.value for k, f in model.facts.items()}}

    @srv.tool()
    def answer_questions(alias: str, answers: dict[str, Any]) -> str:
        """Record the user's answers, keyed by question key (e.g. {"fiscal_start_month": "Jul"})."""
        saved = ws(alias).save_answers(answers)
        return f"saved; {len(saved)} answers on file"

    @srv.tool()
    def generate_blueprint(alias: str) -> dict[str, Any]:
        """Run the full pipeline and write a new output pack. Returns the design summary and file paths."""
        from .generate.pack import write_pack
        from .pipeline import run

        w = ws(alias)
        out = w.next_run_dir()
        result = run(w.run_inputs(), log_dir=out)
        files = write_pack(result, out)
        m = result.model
        return {"pack_folder": str(out.resolve()), "files": [str(f.relative_to(out)) for f in files],
                "cubes": [f"{c.name} ({c.storage.value}, {c.purpose})" for c in m.cubes],
                "dimensions": [f"{d.name} ({d.density or d.hierarchy_type})" for d in m.dimensions],
                "decisions": [f"{d.id} [{d.confidence}] {d.statement}" for d in m.decisions
                              if not d.rule_id.startswith("MEM")],
                "findings": [f"{f.level}: {f.message}" for f in m.findings if f.level != "info"],
                "open_questions": [q.question for q in m.questions]}

    @srv.tool()
    def list_rules() -> list[str]:
        """List the design rules the generator applies (id, scope, condition)."""
        from .kb import load_rules

        rules, _ = load_rules()
        return [f"{r.id} [{r.scope}] when {r.when}" for r in rules]

    return srv


def main(root: Path) -> None:
    build_server(root).run()
