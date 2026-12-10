from conftest import sample

from epmbp.extract.heuristic import extract
from epmbp.ingest import Redactor, split_sentences


def facts(name):
    return {k: f.value for k, f in extract(split_sentences(sample(name))).facts.items()}


def test_sentence_ids_and_bullets():
    s = split_sentences("Intro line.\n- First bullet item\n- Second, e.g. this one. Next sentence here.")
    assert [x.id for x in s] == ["S-001", "S-002", "S-003", "S-004"]
    assert s[2].text == "Second, e.g. this one."


def test_epbcs_sample_facts():
    f = facts("01")
    assert f["platform"] == "epbcs"
    assert f["fiscal_start_month"] == "Jul"
    assert f["currencies"] == ["USD", "GBP"]
    assert f["count_entity"] == 400 and f["count_product"] == 1200
    assert f["forecast_horizon_months"] == 18 and f["rolling_forecast"] is True
    assert f["approvals"] is True and "Region" in f["entity_levels"]
    assert f["actuals_sources"] == ["Oracle EBS"] and f["drill_through"] is True
    assert f["history_years"] == 3
    assert "epbcs_modules" not in f  # headcount planning is explicitly out of scope


def test_negation_and_scale_words():
    f = facts("02")
    assert f["write_back"] is False
    assert f["purpose"] == "reporting"  # "no data input or budgeting" is not a planning signal
    assert f["count_customer"] == 2_000_000
    assert f["data_volume_rows"] == 250_000_000
    assert f["hosting"] == "cloud"


def test_plants_become_entity():
    f = facts("03")
    assert f["custom_dimensions"] == ["Entity"]
    assert f["count_entity"] == 35
    assert f["allocations"] and f["driver_based"] and f["seeding"]
    assert f["scenarios"] == ["Budget", "Actual"]


def test_every_requirement_cites_a_sentence():
    ex = extract(split_sentences(sample("01")))
    assert ex.requirements and all(r.source_sentence_ids for r in ex.requirements)


def test_redactor_round_trip():
    r = Redactor(["Northwind", "Project Falcon"])
    red = r.redact("Northwind runs Project Falcon; northwind is big.")
    assert "Northwind" not in red and "northwind" not in red
    assert r.restore(red) == "Northwind runs Project Falcon; Northwind is big."
