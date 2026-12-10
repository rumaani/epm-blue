"""Stage 6: validation and sizing. Errors block generation of build files; warnings are reported."""
from __future__ import annotations

import math
from typing import Any

import yaml

from .kb import kb_root
from .model import AppModel, Dimension, Finding, FactSource, Platform, Storage


def limits() -> dict[str, Any]:
    return yaml.safe_load((kb_root() / "limits" / "platform_limits.yaml").read_text())


def sizing(model: AppModel) -> dict[str, Any]:
    if not model.cubes:
        return {}
    primary = model.cubes[0]
    out: dict[str, Any] = {"cube": primary.name, "storage": primary.storage.value}
    if primary.storage == Storage.aso:
        out["note"] = "ASO: no block structure. Size is driven by input-level cells; plan aggregate views after load."
        out["input_rows_estimate"] = model.fact("data_volume_rows")
        return out
    dense = [d for d in model.dimensions if d.density == "dense"]
    sparse = [d for d in model.dimensions if d.density == "sparse"]
    dense_counts = {d.name: _stored_dense(d) for d in dense}
    sparse_counts = {d.name: d.stored_count() for d in sparse}
    cells = math.prod(dense_counts.values()) if dense_counts else 1
    out.update({
        "dense_stored_members": dense_counts,
        "sparse_stored_members": sparse_counts,
        "block_cells": cells,
        "block_size_bytes": cells * 8,
        "potential_blocks": math.prod(sparse_counts.values()) if sparse_counts else 1,
        "assumptions": "Counts use client estimates where members are placeholders; dynamic calc members are "
                       "excluded. In hybrid mode, dynamic sparse parents create no blocks.",
    })
    return out


def _stored_dense(d: Dimension) -> int:
    stored = sum(1 for m in d.members if m.data_storage in ("store", "never share"))
    if d.estimated_members and any(m.placeholder for m in d.members):
        return max(d.estimated_members, stored)
    return max(stored, 1)


def validate(model: AppModel) -> list[Finding]:
    lim = limits()
    F: list[Finding] = []

    def add(level: str, code: str, msg: str, obj: str = "") -> None:
        F.append(Finding(level=level, code=code, message=msg, object=obj))

    app = model.application
    write_back = model.fact("write_back", True)
    primary = model.cubes[0] if model.cubes else None

    # ---- platform constraints
    names = {d.name for d in model.dimensions}
    if app.platform == Platform.epbcs:
        for req in lim["epbcs"]["required_dimensions"]:
            if req not in names:
                add("error", "EPBCS-REQ-DIM", f"Required Planning dimension {req} is missing.")
        if app.multicurrency and "Currency" not in names:
            add("error", "EPBCS-CURRENCY", "Multicurrency is on but there is no Currency dimension.")
        for c in model.cubes:
            if len(c.name) > lim["epbcs"]["max_cube_name_length"]:
                add("error", "EPBCS-CUBE-NAME", f"Cube name {c.name} is longer than "
                    f"{lim['epbcs']['max_cube_name_length']} characters.", c.name)
    if primary and primary.storage == Storage.aso and write_back:
        add("error", "ASO-WRITEBACK", "Write-back is required but the primary cube is ASO. Use BSO/hybrid for input.",
            primary.name)
    if primary and primary.storage == Storage.aso and model.fact("allocations"):
        add("error", "ASO-ALLOC", "Allocations need procedural calcs; the primary cube is ASO.", primary.name)
    if model.fact("intercompany"):
        add("warning", "SCOPE-IC", "Intercompany eliminations mentioned: confirm consolidation ownership (FCCS?).")

    # ---- outline integrity
    seen: dict[str, str] = {}
    for d in model.dimensions:
        mnames = {m.name for m in d.members}
        for m in d.members:
            if m.parent and m.parent not in mnames:
                add("error", "ORPHAN", f"{m.name} has parent {m.parent}, which is not in {d.name}.", d.name)
            if m.name in seen and seen[m.name] != d.name:
                add("error", "DUP-MEMBER", f"{m.name} appears in both {seen[m.name]} and {d.name}.", d.name)
            elif m.name in seen and m.data_storage != "shared":
                add("error", "DUP-MEMBER", f"{m.name} appears twice in {d.name}.", d.name)
            seen[m.name] = d.name
            _naming(m.name, d.name, lim["naming"], add)
            if m.alias:
                if len(m.alias) > lim["naming"]["max_member_length"]:
                    add("warning", "ALIAS-LEN", f"Alias of {m.name} is longer than allowed.", d.name)
        if d.type.value == "accounts" and primary and primary.storage == Storage.aso:
            for m in d.members:
                if m.formula:
                    add("info", "ASO-MDX", f"{m.name}: formula must be written in MDX for ASO.", d.name)

    # ---- dimension counts / density
    if len(model.dimensions) > lim["sizing"]["max_dimensions_warn"]:
        add("warning", "DIM-COUNT", f"{len(model.dimensions)} dimensions: review whether all are needed.")
    dense = [d for d in model.dimensions if d.density == "dense"]
    if len(dense) > lim["sizing"]["max_dense_warn"]:
        add("warning", "DENSE-COUNT", f"{len(dense)} dense dimensions: block size grows multiplicatively.")

    # ---- sizing
    sz = sizing(model)
    model.settings.sizing = sz
    if "block_size_bytes" in sz:
        b = sz["block_size_bytes"]
        lo, hi = lim["sizing"]["block_size_min_bytes"], lim["sizing"]["block_size_max_bytes"]
        if b < lo:
            add("warning", "BLOCK-SMALL", f"Estimated block size {b:,} bytes is under {lo:,}: consider making "
                "another small, well-populated dimension dense.")
        elif b > hi:
            add("warning", "BLOCK-LARGE", f"Estimated block size {b:,} bytes is over {hi:,}: make dense parents "
                "dynamic, or move a dimension to sparse.")
        else:
            add("info", "BLOCK-OK", f"Estimated block size {b:,} bytes is inside the {lo:,}-{hi:,} range.")
        if sz["potential_blocks"] > lim["sizing"]["potential_blocks_warn"]:
            add("warning", "BLOCKS-MANY", f"{sz['potential_blocks']:,} potential blocks: keep sparse parents "
                "dynamic (hybrid) and check sparse dimension sizes.")

    # ---- traceability and confidence
    for r in model.requirements:
        if r.status == "open":
            add("warning", "TRACE-OPEN", f"{r.id} is not yet covered by any design object: {r.text[:90]}", r.id)
    assumed = [k for k, f in model.facts.items() if f.source == FactSource.assumed]
    if assumed:
        add("warning", "ASSUMED", f"{len(assumed)} facts are checklist defaults, not confirmed: {', '.join(assumed)}.")
    ph = sum(1 for d in model.dimensions for m in d.members if m.placeholder)
    if ph:
        add("info", "PLACEHOLDERS", f"{ph} placeholder members mark structure only; replace with client metadata.")
    model.findings = F
    return F


def _naming(name: str, dim: str, rules: dict[str, Any], add) -> None:
    if len(name) > rules["max_member_length"]:
        add("error", "NAME-LEN", f"{name} is longer than {rules['max_member_length']} characters.", dim)
    if name[:1] in rules["illegal_leading"]:
        add("error", "NAME-LEAD", f"{name} starts with a character that is not allowed.", dim)
    if any(c in name for c in rules["illegal_chars"]):
        add("error", "NAME-CHAR", f"{name} contains a character that is not allowed.", dim)
    if name.upper() in rules["reserved_words"]:
        add("error", "NAME-RESERVED", f"{name} is a reserved word.", dim)
