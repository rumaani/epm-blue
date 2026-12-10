"""Local web UI: standard library HTTP server bound to 127.0.0.1. No data leaves the laptop
(unless the engagement is configured to use a cloud LLM)."""
from __future__ import annotations

import json
import mimetypes
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from ..workspace import Workspace

STATIC = Path(__file__).resolve().parent / "static"
ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,40}$")


def _summary(model) -> dict:
    return {
        "platform": model.application.platform.value,
        "cubes": [{"name": c.name, "storage": c.storage.value, "purpose": c.purpose} for c in model.cubes],
        "dimensions": [{"name": d.name, "type": d.type.value, "density": d.density, "aso": d.hierarchy_type,
                        "members": d.estimated_members} for d in model.dimensions],
        "decisions": [{"id": d.id, "statement": d.statement, "rule": d.rule_id, "confidence": d.confidence}
                      for d in model.decisions],
        "findings": [f.model_dump() for f in model.findings],
        "requirements": [{"id": r.id, "text": r.text, "status": r.status} for r in model.requirements],
        "sizing": model.settings.sizing,
    }


class Handler(BaseHTTPRequestHandler):
    root: Path = Path("engagements")

    def log_message(self, fmt, *args):  # quieter console
        pass

    # ------------------------------------------------------------------ helpers
    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("content-length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _ws(self, alias: str) -> Workspace:
        if not ALIAS.match(alias):
            raise ValueError("engagement names use letters, digits, - and _")
        return Workspace(self.root / alias)

    def _file(self, path: Path, download: bool = False) -> None:
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("content-type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        if download:
            self.send_header("content-disposition", f'attachment; filename="{path.name}"')
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------------ routes
    def do_GET(self):
        try:
            parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]
            if not parts:
                return self._file(STATIC / "index.html")
            if parts[:2] == ["api", "engagements"] and len(parts) == 2:
                self.root.mkdir(parents=True, exist_ok=True)
                return self._json(sorted(p.name for p in self.root.iterdir() if Workspace(p).exists()))
            if parts[:2] == ["api", "engagements"] and len(parts) == 3:
                ws = self._ws(parts[2])
                if not ws.exists():
                    return self._json({"error": "not found"}, 404)
                latest = ws.latest_run()
                return self._json({"config": ws.config(), "inputs": [p.name for p in ws.input_files()],
                                   "answers": ws.answers(), "overrides": ws.overrides(),
                                   "latest_run": latest.name if latest else None})
            if parts[:2] == ["api", "engagements"] and len(parts) >= 6 and parts[3] == "runs":
                ws = self._ws(parts[2])
                base = (ws.path / "runs" / parts[4]).resolve()
                target = (base / "/".join(parts[5:])).resolve()
                if not str(target).startswith(str(base)) or not target.is_file():
                    return self._json({"error": "not found"}, 404)
                return self._file(target, download=True)
            return self._json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 400)

    def do_POST(self):
        try:
            parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]
            body = self._body()
            if parts == ["api", "engagements"]:
                ws = self._ws(body.get("alias", ""))
                Workspace.init(ws.path, body.get("client") or ws.path.name, body.get("llm", "heuristic"))
                return self._json({"ok": True, "alias": ws.path.name})
            if len(parts) != 4 or parts[:2] != ["api", "engagements"]:
                return self._json({"error": "not found"}, 404)
            ws = self._ws(parts[2])
            if not ws.exists():
                return self._json({"error": "not found"}, 404)
            action = parts[3]
            if action == "inputs":
                text = (body.get("text") or "").strip()
                if not text:
                    return self._json({"error": "empty text"}, 400)
                p = ws.add_input(text=text)
                return self._json({"ok": True, "file": p.name})
            if action == "answers":
                return self._json({"ok": True, "answers": ws.save_answers(body.get("answers") or {})})
            if action == "analyze":
                from ..pipeline import analyze

                inp = ws.run_inputs()
                if not inp.texts:
                    return self._json({"error": "add requirement text first"}, 400)
                model, log = analyze(inp, log_dir=ws.path / "logs", question_limit=body.get("limit", 5))
                return self._json({
                    "log": log, "questions": [q.model_dump() for q in model.questions],
                    "facts": {k: {"value": f.value, "source": f.source.value} for k, f in model.facts.items()},
                    "requirements": [{"id": r.id, "text": r.text, "categories": r.categories}
                                     for r in model.requirements]})
            if action == "run":
                from ..generate.pack import write_pack
                from ..pipeline import run

                inp = ws.run_inputs()
                if not inp.texts:
                    return self._json({"error": "add requirement text first"}, 400)
                out = ws.next_run_dir()
                result = run(inp, log_dir=out)
                files = write_pack(result, out)
                return self._json({"run": out.name, "log": result.log,
                                   "files": [str(f.relative_to(out)) for f in files],
                                   **_summary(result.model)})
            return self._json({"error": "unknown action"}, 404)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json({"error": str(e)}, 400)


def make_server(root: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    root.mkdir(parents=True, exist_ok=True)
    handler = type("BoundHandler", (Handler,), {"root": root})
    return ThreadingHTTPServer((host, port), handler)


def serve(root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    srv = make_server(root, host, port)
    print(f"EPM Blueprint Generator UI on http://{host}:{port}  (engagements in {root.resolve()})  Ctrl+C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
