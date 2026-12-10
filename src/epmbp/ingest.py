"""Stage 1: normalize requirement text, number sentences, optionally redact names."""
from __future__ import annotations

import re
from pathlib import Path

from .model import Sentence

_ABBREV = re.compile(r"\b(e\.g|i\.e|etc|vs|approx|incl|Inc|Ltd|Co|Corp|No|Mr|Ms|Dr)\.", re.I)


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = text.replace("–", "-").replace("—", " - ").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def split_sentences(text: str, source: str = "", start: int = 1) -> list[Sentence]:
    """Split on sentence ends and on list items / line breaks (RFP text is often bulleted)."""
    text = normalize(text)
    protected = _ABBREV.sub(lambda m: m.group(0).replace(".", "․"), text)
    chunks: list[str] = []
    for line in protected.split("\n"):
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)]|[a-z][.)])\s+", "", line).strip()
        if not line:
            continue
        parts = re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9\"(])", line)
        chunks.extend(p.strip() for p in parts if p.strip())
    out = []
    n = start
    for c in chunks:
        c = c.replace("․", ".")
        if len(re.sub(r"\W", "", c)) < 3:
            continue
        out.append(Sentence(id=f"S-{n:03d}", text=c, source=source))
        n += 1
    return out


def load_inputs(paths: list[Path]) -> list[Sentence]:
    sentences: list[Sentence] = []
    for p in paths:
        text = read_text_file(p)
        sentences.extend(split_sentences(text, source=p.name, start=len(sentences) + 1))
    return sentences


def read_text_file(p: Path) -> str:
    suffix = p.suffix.lower()
    if suffix == ".docx":
        import docx  # python-docx

        d = docx.Document(str(p))
        lines = [para.text for para in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                lines.append(" | ".join(c.text for c in row.cells))
        return "\n".join(lines)
    return p.read_text(encoding="utf-8", errors="replace")


class Redactor:
    """Replaces client-specific terms with aliases before any LLM call; restores after."""

    def __init__(self, terms: dict[str, str] | list[str] | None = None):
        if isinstance(terms, list):
            terms = {t: f"[TERM{i + 1}]" for i, t in enumerate(terms)}
        self.map: dict[str, str] = dict(terms or {})

    def redact(self, text: str) -> str:
        for real in sorted(self.map, key=len, reverse=True):
            text = re.sub(re.escape(real), self.map[real], text, flags=re.I)
        return text

    def restore(self, text: str) -> str:
        for real, alias in self.map.items():
            text = text.replace(alias, real)
        return text
