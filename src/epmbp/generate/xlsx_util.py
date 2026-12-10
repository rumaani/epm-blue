"""Small openpyxl helpers so every workbook looks the same: bold header, frozen pane, filters, widths."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
NOTE_FONT = Font(italic=True, color="595959")


def new_book() -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    return wb


def table_sheet(wb: Workbook, title: str, headers: list[str], rows: Iterable[Iterable[Any]],
                note: str | None = None, widths: dict[str, int] | None = None) -> None:
    ws = wb.create_sheet(title=title[:31])
    start = 1
    if note:
        ws.cell(row=1, column=1, value=note).font = NOTE_FONT
        start = 3
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=start, column=c, value=h)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    n = start
    for r in rows:
        n += 1
        for c, v in enumerate(r, 1):
            if isinstance(v, (list, tuple)):
                v = ", ".join(map(str, v))
            elif isinstance(v, dict):
                v = "; ".join(f"{k}: {x}" for k, x in v.items())
            cell = ws.cell(row=n, column=c, value=v)
            cell.alignment = Alignment(vertical="top", wrap_text=isinstance(v, str) and len(v) > 40)
    ws.freeze_panes = ws.cell(row=start + 1, column=1)
    if n > start:
        ws.auto_filter.ref = f"A{start}:{get_column_letter(len(headers))}{n}"
    for c, h in enumerate(headers, 1):
        letter = get_column_letter(c)
        width = (widths or {}).get(h)
        if width is None:
            longest = max([len(str(h))] + [len(str(ws.cell(row=r, column=c).value or ""))
                                           for r in range(start + 1, min(n, start + 200) + 1)])
            width = min(max(10, longest + 2), 60)
        ws.column_dimensions[letter].width = width


def save(wb: Workbook, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
