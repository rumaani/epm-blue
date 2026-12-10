"""Stages 4-5: decide platform/topology with rules, then build the AppModel's design objects."""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

import yaml

from .expr import evaluate
from .kb import kb_root
from .model import (AppModel, Application, CalcIntent, Cube, Dimension, DimType, Integration, Member,
                    Platform, Security, SecurityGroup, Storage)
from .rules import RulesEngine

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
SAMPLE_PLACEHOLDERS = 3  # placeholder members created per level (structure only)


def build(model: AppModel, engine: RulesEngine, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    design: dict[str, Any] = {"reporting_cube": False, "reporting_storage": None}
    engine.run_app(model, design)
    for k, v in (overrides or {}).items():  # architect overrides win, and are recorded
        design[k] = v
        model.add_decision(f"Architect override: {k} = {v!r}.", "OVERRIDE", rationale="Set in overrides.yaml",
                           source="architect")
    _application(model, design)
    _dimensions(model, design)
    _cubes(model, design)
    engine.run_dimensions(model, design)
    _order(model)
    engine.run_members(model, design, lambda d, m: {"is_ratio": m.ratio,
                                                    "primary_storage": design.get("primary_storage")})
    _calc_intents(model, design)
    _integrations(model, design)
    _security(model, design)
    _settings(model, design)
    _trace(model)
    return design


# --------------------------------------------------------------------------- application

def _application(model: AppModel, design: dict[str, Any]) -> None:
    f = model.fact
    alias = re.sub(r"[^A-Za-z0-9]", "", model.engagement.client_alias.upper())[:8] or "PLANAPP"
    fy_start = f("fiscal_start_month", "Jan")
    today = date.fromisoformat(model.engagement.as_of)
    start_idx = MONTHS.index(fy_start) + 1 if fy_start in MONTHS else 1
    # fiscal year label = calendar year in which the fiscal year ends
    cur_fy = today.year if (start_idx == 1 or today.month < start_idx) else today.year + 1
    horizon_years = math.ceil((f("forecast_horizon_months", 12) or 12) / 12)
    end_fy = cur_fy + max(f("plan_years", 1) or 1, horizon_years)
    start_fy = cur_fy - (f("history_years", 2) or 2)
    currencies = list(f("currencies", ["USD"]) or ["USD"])
    rep = f("reporting_currency") or currencies[0]
    if rep not in currencies:
        currencies.insert(0, rep)
    model.application = Application(
        name=alias, platform=Platform(f("platform", "epbcs")), app_type=design.get("app_type", ""),
        modules=list(f("epbcs_modules", []) or []), multicurrency=bool(f("multicurrency", False)),
        currencies=currencies, reporting_currency=rep, fiscal_start_month=fy_start,
        start_year=start_fy, current_year=cur_fy, end_year=end_fy,
    )
    design["current_fy"] = cur_fy


# --------------------------------------------------------------------------- dimensions

def _m(name: str, parent: str | None, **kw: Any) -> Member:
    return Member(name=name, parent=parent, **kw)


def _dimensions(model: AppModel, design: dict[str, Any]) -> None:
    app = model.application
    names = {k: f.value for k, f in model.facts.items()} | design
    dims: list[Dimension] = []

    # Account
    acc = Dimension(name="Account", type=DimType.accounts, estimated_members=model.fact("count_account"))
    acc.members.append(_m("Account", None, data_storage="label only"))
    tpl = yaml.safe_load((kb_root() / "templates" / "accounts.yaml").read_text())["accounts"]

    def add(items: list[dict], parent: str) -> None:
        for it in items:
            if it.get("when") and not evaluate(it["when"], names):
                continue
            mem = _m(it["name"], parent, alias=it.get("alias"), account_type=it.get("account_type"),
                     consolidation=it.get("consolidation", "+"), placeholder=it.get("placeholder", False),
                     formula=it.get("formula"), data_storage=it.get("data_storage", "store"))
            mem.ratio = bool(it.get("ratio"))
            acc.members.append(mem)
            add(it.get("children", []), it["name"])

    add(tpl, "Account")
    dims.append(acc)

    # Period
    per = Dimension(name="Period", type=DimType.time)
    per.members.append(_m("Period", None, data_storage="label only"))
    per.members.append(_m("YearTotal", "Period", alias="Year Total"))
    start = MONTHS.index(app.fiscal_start_month) if app.fiscal_start_month in MONTHS else 0
    order = MONTHS[start:] + MONTHS[:start]
    weekly = design.get("weekly")
    wk = 1
    for q in range(4):
        qn = f"Q{q + 1}"
        per.members.append(_m(qn, "YearTotal"))
        for i, mon in enumerate(order[q * 3:(q + 1) * 3]):
            per.members.append(_m(mon, qn))
            if weekly:
                for _ in range(5 if i == 2 else 4):  # 4-4-5
                    per.members.append(_m(f"W{wk:02d}", mon))
                    wk += 1
    if app.platform == Platform.epbcs:
        per.members.append(_m("BegBalance", "Period", alias="Beginning Balance", consolidation="~"))
    dims.append(per)

    # Years
    yrs = Dimension(name="Years", type=DimType.years)
    yrs.members.append(_m("Years", None))
    for y in range(app.start_year, app.end_year + 1):
        yrs.members.append(_m(f"FY{y % 100:02d}", "Years", alias=f"Fiscal {y}"))
    dims.append(yrs)

    # Scenario
    sc = Dimension(name="Scenario", type=DimType.scenario)
    sc.members.append(_m("Scenario", None))
    wanted = ["Actual"] + [s for s in (model.fact("scenarios") or []) if s != "Actual"]
    purpose = model.fact("purpose", "planning")
    if purpose in ("planning", "both") and not {"Budget", "Plan", "Forecast"} & set(wanted):
        wanted += ["Plan", "Forecast"]
    if model.fact("rolling_forecast") and "Forecast" not in wanted:
        wanted.append("Forecast")
    seen = []
    for s in wanted:
        if s not in seen:
            seen.append(s)
            sc.members.append(_m(s, "Scenario"))
    dims.append(sc)

    # Version
    ver = Dimension(name="Version", type=DimType.version)
    ver.members.append(_m("Version", None))
    for v in (["Working", "Final"] if app.platform == Platform.epbcs or purpose != "reporting" else ["Final"]):
        ver.members.append(_m(v, "Version"))
    dims.append(ver)

    # Entity (always present) + custom dimensions
    custom = list(dict.fromkeys(model.fact("custom_dimensions", []) or []))
    if "Entity" not in custom:
        custom.insert(0, "Entity")
    for name in custom:
        dims.append(_generic_dim(model, name))

    # Currency
    if app.multicurrency:
        cur = Dimension(name="Currency", type=DimType.currency)
        cur.members.append(_m("Currency", None))
        cur.members.append(_m("Local", "Currency", alias="Local currency (input)"))
        for c in app.currencies:
            cur.members.append(_m(c, "Currency", alias=f"Reporting {c}"))
        dims.append(cur)

    # link requirements that mention each dimension
    for d in dims:
        key = d.name.lower()
        pats = {"account": r"\baccount|p&l|line item|balance sheet",
                "period": r"\bmonth|week|quarter|period|fiscal", "years": r"\byears?\b|fiscal",
                "scenario": r"\bactual|budget|forecast|plan\b|outlook", "version": r"\bversion|draft|final|approv",
                "currency": r"\bcurrenc|[A-Z]{3}\b|fx"}.get(key)
        for r in model.requirements:
            text = r.text
            if pats and re.search(pats, text, re.I if key != "currency" else 0):
                d.requirement_ids.append(r.id)
            elif key == "entity" and re.search(r"cost cent|department|entit|region|business unit", text, re.I):
                d.requirement_ids.append(r.id)
            elif key not in ("account", "period", "years", "scenario", "version", "currency", "entity") and \
                    re.search(r"\b" + re.escape(key), text, re.I):
                d.requirement_ids.append(r.id)
    model.dimensions = dims


def _generic_dim(model: AppModel, name: str) -> Dimension:
    is_entity = name == "Entity"
    d = Dimension(name=name, type=DimType.entity if is_entity else DimType.generic,
                  estimated_members=model.fact(f"count_{name.lower()}"))
    d.members.append(_m(name, None))
    total = f"Total_{name}"
    d.members.append(_m(total, name, alias=f"Total {name}"))
    levels = list(model.fact("entity_levels", []) or []) if is_entity else []
    parents = [total]
    for lvl in levels:
        nxt = []
        for p in parents:
            for i in range(1, SAMPLE_PLACEHOLDERS + 1 if p == total else 2):
                nm = f"{lvl}_PH_{len(nxt) + 1:02d}"
                d.members.append(_m(nm, p, alias=f"{lvl} {len(nxt) + 1}", placeholder=True))
                nxt.append(nm)
        parents = nxt
    leaf = "CC" if is_entity else name[:4]
    n = 1
    for p in parents:
        for _ in range(SAMPLE_PLACEHOLDERS if len(parents) == 1 else 1):
            d.members.append(_m(f"{leaf}_PH_{n:03d}", p, alias=f"{name} {n}", placeholder=True))
            n += 1
    if is_entity and model.fact("multicurrency"):
        d.notes.append("Assign each level-0 entity its local currency (entity base currency).")
    if d.estimated_members is None:
        d.notes.append("Member count unknown: confirm with the client for sizing.")
    return d


def _order(model: AppModel) -> None:
    aso_weight = {"accounts": 10, "time": 11, "scenario": 90, "version": 90, "years": 90, "currency": 90}

    def key(d: Dimension) -> tuple:
        size = d.stored_count()
        if d.density is None:  # ASO primary: accounts, time, aggregating by size, non-aggregating last
            return (aso_weight.get(d.type.value, 50), size)
        # dense: largest first; aggregating sparse: smallest first; non-aggregating last
        return (d.order_weight, -size if d.density == "dense" else size)

    model.dimensions.sort(key=key)
    for c in model.cubes:
        c.dimensions = [d.name for d in model.dimensions]


# --------------------------------------------------------------------------- cubes

def _cubes(model: AppModel, design: dict[str, Any]) -> None:
    dims = [d.name for d in model.dimensions]
    cubes = [Cube(name=design.get("primary_cube", "Plan"), storage=Storage(design.get("primary_storage", "hybrid")),
                  purpose=design.get("primary_purpose", "input"), dimensions=dims)]
    if design.get("reporting_cube"):
        cubes.append(Cube(name=design.get("reporting_cube_name", "Rpt"), storage=Storage.aso, purpose="reporting",
                          dimensions=dims))
    model.cubes = cubes


# --------------------------------------------------------------------------- calc, integration, security

def _calc_intents(model: AppModel, design: dict[str, Any]) -> None:
    p = design.get("primary_cube", "Plan")
    epbcs = model.application.platform == Platform.epbcs
    rule_kind = "business rule" if epbcs else "calc script"
    items: list[tuple[str, str, str, str]] = []
    if design.get("primary_storage") != "ASO":
        items.append(("Aggregate the input cube after loads (stored levels only)", "batch", rule_kind, "aggregat|roll"))
    if design.get("calc_on_save"):
        items.append(("Calculate the form's POV on save (formulas, subtotals, currency)", "on save", rule_kind,
                      "enter|input|submit|form"))
    if design.get("rolling_window"):
        items.append(("Roll the forecast window: update substitution variables and seed the new month",
                      "admin", rule_kind, "rolling|forecast"))
    if design.get("fx_calc"):
        items.append(("Translate Local to reporting currencies", "on save + batch", rule_kind, r"currenc|USD|GBP|EUR"))
    if model.fact("allocations"):
        items.append(("Allocate shared costs using Alloc_Basis drivers", "batch", rule_kind, "allocat"))
    if design.get("driver_accounts"):
        items.append(("Calculate driver-based lines from rates and volumes", "on save", rule_kind, "driver"))
    if design.get("seed_rule"):
        items.append(("Seed plan/forecast from actuals or prior year", "admin", rule_kind, "seed|prior year|trend"))
    if design.get("push_to_reporting"):
        items.append((f"Push calculated data to {design.get('reporting_cube_name')}", "on save + batch",
                      "data map / Smart Push" if epbcs else "export/load or partition", "report"))
    for i, (desc, trig, art, pat) in enumerate(items, 1):
        reqs = [r.id for r in model.requirements if re.search(pat, r.text, re.I)]
        model.calc_intents.append(CalcIntent(id=f"C-{i:02d}", description=desc, cube=p, trigger=trig,
                                             artifact=art, requirement_ids=reqs))
    if model.cubes and model.cubes[0].storage == Storage.aso:
        for c in model.calc_intents:
            c.artifact = "MDX formula / ASO custom calc"


def _integrations(model: AppModel, design: dict[str, Any]) -> None:
    srcs = model.fact("actuals_sources", []) or []
    method = design.get("integration_method", "")
    for i, s in enumerate(srcs, 1):
        reqs = [r.id for r in model.requirements if "integration" in r.categories]
        model.integrations.append(Integration(
            id=f"I-{i:02d}", source_system=s, frequency=model.fact("load_frequency", "monthly"),
            grain="level-0 Account x Entity x Period (plus custom dimensions)",
            target_cube=design.get("primary_cube", "Plan"),
            method=("Direct ERP Cloud integration" if design.get("fusion_direct") and "Fusion" in s else method),
            drill_through=bool(model.fact("drill_through")), requirement_ids=reqs))
    if model.fact("multicurrency"):
        model.integrations.append(Integration(id=f"I-{len(srcs) + 1:02d}", source_system="FX rates (treasury or ERP)",
                                              frequency="monthly", grain="rate type x currency x period",
                                              target_cube=design.get("primary_cube", "Plan"), method=method))


def _security(model: AppModel, design: dict[str, Any]) -> None:
    epbcs = model.application.platform == Platform.epbcs
    sec = Security()
    secured = "Entity" if design.get("secure_entity") else ""
    if secured:
        sec.secured_dimensions = [secured]
    roles = [("EPM_Admins", "Service Administrator" if epbcs else "Application Manager",
              {}, "Build, metadata, security and rule administration")]
    if model.fact("write_back", True):
        roles.append(("EPM_Power_Users", "Power User" if epbcs else "Database Update",
                      {secured: "@IDescendants(Total_Entity): write"} if secured else {},
                      "Run admin rules and manage forms for their scope"))
        roles.append(("EPM_Planners_<Region>", "User" if epbcs else "Database Update",
                      {secured: "@IDescendants(<Region>): write"} if secured else {},
                      "Enter and submit plans for their entities (one group per region/owner)"))
    roles.append(("EPM_Viewers", "Viewer" if epbcs else "Database Access",
                  {secured: "@IDescendants(Total_Entity): read"} if secured else {}, "Read-only reporting"))
    if design.get("audit_enabled"):
        roles.append(("EPM_Auditors", "Viewer" if epbcs else "Database Access",
                      {secured: "@IDescendants(Total_Entity): read"} if secured else {},
                      "Read-only access for control testing; no admin rights"))
    sec.groups = [SecurityGroup(name=n, role=r, access=a, description=d) for n, r, a, d in roles]
    if design.get("approval_units"):
        levels = model.fact("entity_levels", []) or []
        sec.approvals = {"dimension": "Entity", "unit_level": "level 0 entities (cost centers)",
                         "promotion_path": " -> ".join(["Cost center owner"] + [f"{lvl} reviewer" for lvl in levels]
                                                      + ["Finance approver"]),
                         "scenarios_versions": "Plan/Forecast x Working"}
    model.security = sec


def _settings(model: AppModel, design: dict[str, Any]) -> None:
    app = model.application
    cy = design.get("current_fy", app.start_year)
    sv = {"CurYr": f"FY{cy % 100:02d}", "PriorYr": f"FY{(cy - 1) % 100:02d}", "NextYr": f"FY{(cy + 1) % 100:02d}",
          "CurMonth": app.fiscal_start_month}
    if design.get("rolling_window"):
        sv["FcstStartMonth"] = app.fiscal_start_month
        sv["FcstStartYr"] = sv["CurYr"]
        sv["FcstHorizonMonths"] = str(model.fact("forecast_horizon_months", 12))
    model.settings.substitution_variables = sv
    if app.platform == Platform.essbase:
        es: dict[str, Any] = {"application": app.name, "cubes": [c.name for c in model.cubes]}
        if any(c.storage == Storage.hybrid for c in model.cubes):
            es["essbase.cfg"] = {"ASODYNAMICAGGINBSO": "FULL  # hybrid mode; confirm default for the target release"}
        es["unicode"] = "consider for multi-language aliases"
        model.settings.essbase = es
    else:
        model.settings.epbcs = {
            "application_type": design.get("app_type", "custom"),
            "modules": app.modules, "cubes": [f"{c.name} ({c.storage.value})" for c in model.cubes],
            "multicurrency": design.get("currency_approach", "off"),
            "reporting_currency": app.reporting_currency if app.multicurrency else "n/a",
            "fiscal_start_month": app.fiscal_start_month,
            "years": f"FY{app.start_year % 100:02d} to FY{app.end_year % 100:02d}",
            "period_granularity": model.fact("period_granularity", "monthly"),
            "approvals": "on" if design.get("approval_units") else "off",
            "audit": "on" if design.get("audit_enabled") else "default",
        }


def _trace(model: AppModel) -> None:
    by_req: dict[str, list[str]] = {}

    def link(req_ids: list[str], obj: str) -> None:
        for r in req_ids:
            by_req.setdefault(r, []).append(obj)

    for d in model.dimensions:
        link(d.requirement_ids, f"dimension:{d.name}")
    for c in model.calc_intents:
        link(c.requirement_ids, f"calc:{c.id}")
    for i in model.integrations:
        link(i.requirement_ids, f"integration:{i.id}")
    for dec in model.decisions:
        link(dec.requirement_ids, f"decision:{dec.id}")
    # categories answered by topology/process decisions even when the sentence names no fact
    cat_rules = {
        "platform": ("PLAT-",), "performance": ("PLAT-", "CALC-001", "HOUSE-001"),
        "reporting": ("PLAT-EP-004", "PLAT-ES-001", "PLAT-ES-004", "CALC-005"),
        "input_workflow": ("CALC-001", "SEC-002"), "metadata": ("INT-005",),
        "security": ("SEC-001",), "audit": ("SEC-003",), "integration": ("INT-",),
    }
    for r in model.requirements:
        for cat in r.categories:
            for dec in model.decisions:
                if any(dec.rule_id.startswith(p) for p in cat_rules.get(cat, ())):
                    by_req.setdefault(r.id, []).append(f"decision:{dec.id}")
        if "security" in r.categories and model.security.groups:
            by_req.setdefault(r.id, []).append("security:groups")
        objs = sorted(set(by_req.get(r.id, [])))
        r.designed_by = objs
        r.status = "designed" if objs else "open"
