"""LLM providers behind one interface. Standard library only (urllib), so nothing extra to install.

Providers:
  heuristic  - no LLM; offline keyword extraction only (default)
  ollama     - local model via Ollama (http://localhost:11434), nothing leaves the laptop
  anthropic  - Anthropic API (ANTHROPIC_API_KEY); use only for anonymized or approved text
  openai     - any OpenAI-compatible endpoint (EPMBP_LLM_BASE_URL + EPMBP_LLM_API_KEY): Azure OpenAI,
               OCI Generative AI OpenAI-compatible endpoints, vLLM, LM Studio, etc.

Every call is appended to the run's llm_log.jsonl (model, prompt version, timing, sizes, and the
full prompt/response unless EPMBP_LOG_PROMPTS=0) so a design can be audited later.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class LLMError(RuntimeError):
    pass


@dataclass
class LLMConfig:
    provider: str = "heuristic"
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    timeout: int = 180

    @classmethod
    def from_env(cls, provider: str | None = None, model: str | None = None) -> "LLMConfig":
        p = (provider or os.environ.get("EPMBP_LLM", "heuristic")).lower()
        defaults = {"ollama": "llama3.1:8b", "anthropic": "claude-sonnet-5-5", "openai": "gpt-4o"}
        return cls(
            provider=p,
            model=model or os.environ.get("EPMBP_MODEL") or defaults.get(p, ""),
            base_url=os.environ.get("EPMBP_LLM_BASE_URL", "http://localhost:11434" if p == "ollama" else ""),
            api_key=os.environ.get("EPMBP_LLM_API_KEY") or (os.environ.get("ANTHROPIC_API_KEY", "")
                                                             if p == "anthropic" else ""),
        )


class LLM:
    def __init__(self, cfg: LLMConfig, log_path: Path | None = None):
        self.cfg = cfg
        self.log_path = log_path

    @property
    def enabled(self) -> bool:
        return self.cfg.provider != "heuristic"

    def complete_json(self, system: str, user: str, prompt_version: str) -> dict:
        if not self.enabled:
            raise LLMError("no LLM configured")
        t0 = time.time()
        err = None
        text = ""
        try:
            text = self._call(system, user)
            data = _parse_json(text)
            return data
        except Exception as e:  # noqa: BLE001 - logged and re-raised
            err = str(e)
            raise LLMError(err) from e
        finally:
            self._log(prompt_version, system, user, text, time.time() - t0, err)

    # ------------------------------------------------------------------ providers
    def _call(self, system: str, user: str) -> str:
        p = self.cfg.provider
        if p == "anthropic":
            if not self.cfg.api_key:
                raise LLMError("set ANTHROPIC_API_KEY")
            body = {"model": self.cfg.model, "max_tokens": 8000, "system": system,
                    "messages": [{"role": "user", "content": user}], "temperature": 0}
            r = _post("https://api.anthropic.com/v1/messages", body,
                      {"x-api-key": self.cfg.api_key, "anthropic-version": "2023-06-01"}, self.cfg.timeout)
            return "".join(b.get("text", "") for b in r.get("content", []))
        if p == "ollama":
            body = {"model": self.cfg.model, "stream": False, "format": "json", "options": {"temperature": 0},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            r = _post(self.cfg.base_url.rstrip("/") + "/api/chat", body, {}, self.cfg.timeout)
            return r.get("message", {}).get("content", "")
        if p == "openai":
            if not self.cfg.base_url:
                raise LLMError("set EPMBP_LLM_BASE_URL (OpenAI-compatible endpoint, e.g. https://.../v1)")
            body = {"model": self.cfg.model, "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            headers = {"Authorization": f"Bearer {self.cfg.api_key}"} if self.cfg.api_key else {}
            if os.environ.get("EPMBP_LLM_AZURE"):
                headers = {"api-key": self.cfg.api_key}
            r = _post(self.cfg.base_url.rstrip("/") + "/chat/completions", body, headers, self.cfg.timeout)
            return r["choices"][0]["message"]["content"]
        raise LLMError(f"unknown provider {p!r}")

    def _log(self, version: str, system: str, user: str, out: str, secs: float, err: str | None) -> None:
        if not self.log_path:
            return
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "provider": self.cfg.provider, "model": self.cfg.model,
               "prompt_version": version, "seconds": round(secs, 2), "prompt_chars": len(system) + len(user),
               "response_chars": len(out), "error": err}
        if os.environ.get("EPMBP_LOG_PROMPTS", "1") != "0":
            rec.update({"system": system, "user": user, "response": out})
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")


def _post(url: str, body: dict, headers: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise LLMError(f"HTTP {e.code} from {url}: {e.read().decode(errors='replace')[:400]}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"cannot reach {url}: {e.reason}") from e


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise LLMError("model did not return JSON")
    return json.loads(text[start:end + 1])
