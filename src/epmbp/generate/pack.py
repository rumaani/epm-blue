"""Stage 7: write the complete output pack for one run."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import yaml

from ..model import AppModel, Platform
from ..pipeline import RunResult
from . import design_doc, epbcs, essbase, workbooks


def write_pack(result: RunResult, out: Path, zip_it: bool = True) -> list[Path]:
    model: AppModel = result.model
    out.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    data = json.loads(model.model_dump_json())
    p = out / "app_model.yaml"
    p.write_text("# Canonical model. Edit and run `epmbp render` to regenerate the pack from it.\n"
                 + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120))
    files.append(p)

    md = design_doc.markdown(model)
    p = out / "design.md"
    p.write_text(md)
    files.append(p)
    files.append(design_doc.to_docx(md, out / "design.docx"))

    files.append(workbooks.traceability(model, out / "requirements_traceability.xlsx"))
    files.append(workbooks.open_questions(model, out / "open_questions.xlsx"))
    files.append(workbooks.dimensions(model, out / "dimensions.xlsx"))
    files.append(workbooks.security(model, out / "security_matrix.xlsx"))
    files.append(_sizing_md(model, out / "sizing.md"))
    files.append(_validation_md(model, out / "validation_report.md"))

    build_ok = not model.errors()
    if build_ok:
        if model.application.platform == Platform.essbase:
            for c in model.cubes:
                files.append(essbase.app_workbook(model, c, out / "essbase" / f"{essbase.app_names(model)[c.name]}_{c.name}_workbook.xlsx"))
            files.append(essbase.maxl(model, out / "essbase" / "maxl" / "create_app.msh"))
            files.extend(essbase.calc_scripts(model, out / "essbase" / "calc"))
        else:
            files.extend(epbcs.metadata_csvs(model, out / "epbcs" / "metadata"))
            files.append(epbcs.app_settings(model, out / "epbcs" / "app_settings.md"))
            files.append(workbooks.forms_spec(model, out / "epbcs" / "forms_spec.xlsx"))
            files.extend(epbcs.rule_skeletons(model, out / "epbcs" / "rules"))
    else:
        (out / "BUILD_FILES_SKIPPED.txt").write_text(
            "Build files were not generated because validation found errors. See validation_report.md.\n")
        files.append(out / "BUILD_FILES_SKIPPED.txt")

    if zip_it:
        z = out / f"{out.name}_pack.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in out.rglob("*"):
                if f.is_file() and f != z and f.suffix != ".zip":
                    zf.write(f, f.relative_to(out))
        files.append(z)
    return files


def _sizing_md(model: AppModel, path: Path) -> Path:
    sz = model.settings.sizing
    lines = ["# Sizing estimate", ""]
    if "block_size_bytes" in sz:
        lines += [f"- Cube: {sz['cube']} ({sz['storage']})",
                  f"- Block size: {sz['block_size_bytes']:,} bytes ({sz['block_cells']:,} stored dense cells x 8 bytes)",
                  f"- Potential blocks: {sz['potential_blocks']:,}", f"- {sz['assumptions']}", "",
                  "| Dimension | Density | Stored members |", "| --- | --- | --- |"]
        lines += [f"| {k} | dense | {v:,} |" for k, v in sz["dense_stored_members"].items()]
        lines += [f"| {k} | sparse | {v:,} |" for k, v in sz["sparse_stored_members"].items()]
        lines += ["", "Oracle guidance targets roughly 8 KB to 100 KB per block. Recalculate once real member "
                  "counts replace placeholders. Size caches after the first full load from actual file sizes."]
    else:
        lines.append(sz.get("note", "No sizing available."))
    path.write_text("\n".join(lines) + "\n")
    return path


def _validation_md(model: AppModel, path: Path) -> Path:
    order = {"error": 0, "warning": 1, "info": 2}
    lines = ["# Validation report", "",
             f"{len(model.errors())} errors, {sum(f.level == 'warning' for f in model.findings)} warnings, "
             f"{sum(f.level == 'info' for f in model.findings)} info.", "",
             "| Level | Code | Object | Finding |", "| --- | --- | --- | --- |"]
    for f in sorted(model.findings, key=lambda f: order[f.level]):
        lines.append(f"| {f.level} | {f.code} | {f.object} | {f.message.replace('|', '/')} |")
    path.write_text("\n".join(lines) + "\n")
    return path
