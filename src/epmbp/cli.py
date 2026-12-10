"""epmbp command line.

  epmbp init engagements/acme --client Acme        create an engagement workspace
  epmbp add  engagements/acme rfp.txt notes.docx    add requirement text (or --text "...", or - for stdin)
  epmbp ask  engagements/acme                       question loop: answer the top gaps, repeat
  epmbp questions engagements/acme [--all]          list open questions
  epmbp answer engagements/acme fiscal_start_month=Jul count_entity=400
  epmbp run  engagements/acme                       generate a new output pack under runs/
  epmbp run  requirements.txt --out out/            one-off run without a workspace
  epmbp render runs/.../app_model.yaml --out out2/  regenerate files from an edited model
  epmbp rules                                       list rule packs and rules
  epmbp serve                                       local web UI on http://127.0.0.1:8765
  epmbp mcp                                         MCP server over stdio
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from . import __version__


def _ws(path: str):
    from .workspace import Workspace

    ws = Workspace(Path(path))
    if not ws.exists():
        sys.exit(f"{path} is not an engagement workspace. Create it with: epmbp init {path}")
    return ws


def cmd_init(a) -> None:
    from .workspace import Workspace

    ws = Workspace.init(Path(a.path), a.client, a.llm)
    print(f"Workspace ready: {ws.path}\n  add requirement text:  epmbp add {ws.path} <file>\n"
          f"  then:                  epmbp ask {ws.path}   and   epmbp run {ws.path}")


def cmd_add(a) -> None:
    ws = _ws(a.path)
    if a.text:
        print(f"Added {ws.add_input(text=a.text)}")
    for f in a.files:
        if f == "-":
            print(f"Added {ws.add_input(text=sys.stdin.read())}")
        else:
            print(f"Added {ws.add_input(src=Path(f))}")


def _analyze(ws, llm: str | None, limit: int | None):
    from .pipeline import analyze

    inp = ws.run_inputs(llm)
    if not inp.texts:
        sys.exit("No requirement text yet. Add some with: epmbp add <workspace> <file>")
    model, log = analyze(inp, log_dir=ws.path / "logs", question_limit=limit)
    return model, log


def _print_questions(qs) -> None:
    if not qs:
        print("No open questions: every checklist fact is known or answered.")
        return
    for i, q in enumerate(qs, 1):
        opts = f"  [{' / '.join(q.options)}]" if q.options else ""
        print(f"{i}. {q.question}{opts}\n   key: {q.key}   default if unanswered: {q.default!r}\n   why: {q.why}")


def cmd_questions(a) -> None:
    ws = _ws(a.path)
    model, _ = _analyze(ws, a.llm, None if a.all else 5)
    _print_questions(model.questions)


def cmd_answer(a) -> None:
    ws = _ws(a.path)
    new = {}
    for pair in a.pairs:
        if "=" not in pair:
            sys.exit(f"Use key=value, got {pair!r}")
        k, v = pair.split("=", 1)
        new[k.strip()] = yaml.safe_load(v) if v.strip().startswith("[") else v.strip()
    try:
        ws.save_answers(new)
    except ValueError as e:
        sys.exit(f"Not saved: {e}")
    print(f"Saved {len(new)} answer(s) to {ws.answers_file}")


def cmd_ask(a) -> None:
    from .clarify import validate_answer
    from .kb import load_checklist

    ws = _ws(a.path)
    specs = {s.key: s for s in load_checklist()}
    rnd = 1
    while True:
        model, log = _analyze(ws, a.llm, a.batch)
        if rnd == 1:
            print(log[-1])
        if not model.questions:
            print("\nNothing left to ask. Generate the pack with: epmbp run", ws.path)
            return
        print(f"\nRound {rnd}: {len(model.questions)} question(s). Enter = skip (default will be assumed), "
              "q = stop.\n")
        answers = {}
        for q in model.questions:
            opts = f" [{' / '.join(q.options)}]" if q.options else ""
            while True:
                try:
                    v = input(f"{q.question}{opts}\n  (default {q.default!r}) > ").strip()
                except EOFError:
                    v = "q"
                if not v or v.lower() == "q":
                    break
                ok, val, msg = validate_answer(specs.get(q.key), v)
                if ok:
                    answers[q.key] = val
                    break
                print(f"  {msg}")
            if v.lower() == "q":
                ws.save_answers(answers)
                print(f"Saved {len(answers)} answer(s). Run: epmbp run {ws.path}")
                return
        if not answers:
            print("No answers given; remaining gaps will use defaults (flagged as assumed in the pack).")
            return
        ws.save_answers(answers)
        rnd += 1


def _write(result, out: Path) -> None:
    from .generate.pack import write_pack

    files = write_pack(result, out)
    m = result.model
    print("\n".join(result.log))
    print(f"\nOutput pack: {out}  ({len(files)} files)")
    print(f"  platform {m.application.platform.value}; cubes "
          + ", ".join(f"{c.name} ({c.storage.value})" for c in m.cubes))
    errs = m.errors()
    warns = [f for f in m.findings if f.level == "warning"]
    print(f"  {len(m.decisions)} decisions, {len(errs)} errors, {len(warns)} warnings, "
          f"{len(m.questions)} open questions")
    for f in errs:
        print(f"  ERROR {f.code}: {f.message}")


def cmd_run(a) -> None:
    from .llm import LLMConfig
    from .pipeline import RunInputs, run
    from .workspace import Workspace

    p = Path(a.path)
    if p.is_dir() and Workspace(p).exists():
        ws = Workspace(p)
        inp = ws.run_inputs(a.llm)
        if not inp.texts:
            sys.exit("No requirement text yet. Add some with: epmbp add <workspace> <file>")
        out = ws.next_run_dir()
        result = run(inp, log_dir=out)
        _write(result, out)
        return
    from .ingest import read_text_file

    files = [Path(x) for x in [a.path] + a.more]
    answers = yaml.safe_load(Path(a.answers).read_text()) if a.answers else {}
    inp = RunInputs(texts=[(f.name, read_text_file(f)) for f in files], answers=answers or {},
                    client_alias=a.client or files[0].stem, llm=LLMConfig.from_env(a.llm))
    out = Path(a.out or Path("out") / files[0].stem)
    result = run(inp, log_dir=out)
    _write(result, out)


def cmd_render(a) -> None:
    from .generate.pack import write_pack
    from .model import AppModel
    from .pipeline import RunResult
    from .validate import validate

    data = yaml.safe_load(Path(a.model).read_text())
    model = AppModel.model_validate(data)
    validate(model)
    out = Path(a.out)
    files = write_pack(RunResult(model=model, design={}, questions=model.questions,
                                 log=["re-rendered from edited app_model.yaml (rules not re-run)"]), out)
    print(f"Rendered {len(files)} files to {out}; {len(model.errors())} errors")


def cmd_rules(a) -> None:
    from .kb import load_rules

    rules, version = load_rules()
    print(f"Rule packs version {version}: {len(rules)} rules")
    pack = None
    for r in rules:
        if a.pack and a.pack not in r.pack:
            continue
        if r.pack != pack:
            pack = r.pack
            print(f"\n[{pack}]")
        print(f"  {r.id:<12} {r.scope:<9} when {r.when}")


def cmd_serve(a) -> None:
    from .web.server import serve

    serve(Path(a.root), a.host, a.port)


def cmd_mcp(a) -> None:
    from .mcp_server import main

    main(Path(a.root))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="epmbp", description="EPM Blueprint Generator " + __version__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    llm_help = "heuristic (default, offline) | ollama | anthropic | openai"

    s = sub.add_parser("init", help="create an engagement workspace")
    s.add_argument("path")
    s.add_argument("--client")
    s.add_argument("--llm", default="heuristic", help=llm_help)
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("add", help="add requirement text to a workspace")
    s.add_argument("path")
    s.add_argument("files", nargs="*")
    s.add_argument("--text")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("questions", help="list open questions")
    s.add_argument("path")
    s.add_argument("--all", action="store_true")
    s.add_argument("--llm", help=llm_help)
    s.set_defaults(fn=cmd_questions)

    s = sub.add_parser("answer", help="record answers as key=value")
    s.add_argument("path")
    s.add_argument("pairs", nargs="+")
    s.set_defaults(fn=cmd_answer)

    s = sub.add_parser("ask", help="interactive question loop")
    s.add_argument("path")
    s.add_argument("--batch", type=int, default=5, help="questions per round (default 5)")
    s.add_argument("--llm", help=llm_help)
    s.set_defaults(fn=cmd_ask)

    s = sub.add_parser("run", help="generate an output pack")
    s.add_argument("path", help="workspace folder or requirement file")
    s.add_argument("more", nargs="*", help="more requirement files (file mode)")
    s.add_argument("--out")
    s.add_argument("--client")
    s.add_argument("--answers", help="answers YAML (file mode)")
    s.add_argument("--llm", help=llm_help)
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("render", help="regenerate files from an edited app_model.yaml")
    s.add_argument("model")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_render)

    s = sub.add_parser("rules", help="list rules")
    s.add_argument("--pack")
    s.set_defaults(fn=cmd_rules)

    s = sub.add_parser("serve", help="local web UI")
    s.add_argument("--root", default="engagements")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("mcp", help="MCP server (stdio)")
    s.add_argument("--root", default="engagements")
    s.set_defaults(fn=cmd_mcp)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
