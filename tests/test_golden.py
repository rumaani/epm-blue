"""Expected key decisions for the synthetic golden samples. A rule change that moves these is a design change."""
from conftest import run_sample


def fired(result):
    return {d.rule_id for d in result.model.decisions}


def test_epbcs_rolling_forecast(epbcs):
    m = epbcs.model
    assert [(c.name, c.storage.value) for c in m.cubes] == [("PLN", "hybrid"), ("REP", "ASO")]
    assert {"PLAT-EP-001", "PLAT-EP-003", "PLAT-EP-004", "PLAT-ALL-001", "CALC-002", "CALC-003", "CALC-004",
            "INT-001", "INT-004", "SEC-001", "SEC-002", "SEC-003"} <= fired(epbcs)
    assert m.dim("Currency") is not None and m.application.multicurrency
    assert [d.name for d in m.dimensions if d.density == "dense"] == ["Account", "Period"]
    assert m.dimensions[-1].type.value in ("scenario", "version", "years", "currency")
    assert m.application.fiscal_start_month == "Jul"
    assert not m.errors()
    assert all(r.status == "designed" for r in m.requirements)


def test_essbase_aso_reporting(aso):
    m = aso.model
    assert [(c.name, c.storage.value) for c in m.cubes] == [("Rpt", "ASO")]
    assert "PLAT-ES-001" in fired(aso) and "PLAT-ES-002" not in fired(aso)
    assert m.dim("Account").hierarchy_type == "dynamic"
    assert m.dim("Customer").hierarchy_type == "stored"
    assert all(d.density is None for d in m.dimensions)
    assert not m.errors()
    assert m.calc_intents == []  # no BSO calcs for a pure ASO reporting cube


def test_essbase_driver_allocation(bso):
    m = bso.model
    assert [(c.name, c.storage.value) for c in m.cubes] == [("Plan", "hybrid")]  # 60 users: no reporting cube
    assert {"PLAT-ES-002", "CALC-002", "CALC-006", "CALC-007", "INT-002"} <= fired(bso)
    assert m.dim("Account").stored_count() > 0
    assert any(mm.name == "Alloc_Basis" for mm in m.dim("Account").members)
    assert not m.errors()


def test_member_properties(epbcs):
    acc = {mm.name: mm for mm in epbcs.model.dim("Account").members}
    assert acc["Total_Opex"].data_storage == "dynamic calc" and acc["Total_Opex"].consolidation == "-"
    assert acc["Salaries"].variance_reporting == "expense" and acc["Salaries"].time_balance == "flow"
    assert acc["Gross_Margin_Pct"].two_pass and acc["Gross_Margin_Pct"].consolidation == "~"
    assert acc["Ratios"].data_storage == "label only"
    per = {mm.name: mm for mm in epbcs.model.dim("Period").members}
    assert per["Q1"].data_storage == "dynamic calc" and per["Jul"].data_storage == "store"


def test_answers_change_the_design():
    weekly = run_sample("01", answers={"period_granularity": "weekly", "count_account": "1200"})
    per = weekly.model.dim("Period")
    assert sum(1 for mm in per.members if mm.name.startswith("W")) == 52
    assert any(f.code == "BLOCK-LARGE" for f in weekly.model.findings)


def test_assumed_facts_lower_confidence():
    r = run_sample("03")
    sec = next(d for d in r.model.decisions if d.rule_id == "SEC-001")
    assert sec.confidence == "low"  # security_by was never stated, only defaulted
    r2 = run_sample("03", answers={"security_by": "plant"})
    assert next(d for d in r2.model.decisions if d.rule_id == "SEC-001").confidence == "high"


def test_overrides_and_disabled_rules():
    r = run_sample("01", overrides={"reporting_cube": False}, disabled_rules=["SEC-003"])
    assert len(r.model.cubes) == 1
    assert "SEC-003" not in fired(r)
    assert any(d.rule_id == "OVERRIDE" for d in r.model.decisions)
