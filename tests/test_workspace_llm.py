import json

import pytest
from conftest import sample

from epmbp.extract.heuristic import extract
from epmbp.extract.llm_extract import extract_llm
from epmbp.ingest import split_sentences
from epmbp.kb import load_checklist
from epmbp.workspace import Workspace


def test_workspace_flow(tmp_path):
    ws = Workspace.init(tmp_path / "acme", "Acme")
    ws.add_input(text=sample("01"))
    with pytest.raises(ValueError):
        ws.save_answers({"write_back": "July", "count_entity": "lots"})
    assert ws.answers() == {}
    saved = ws.save_answers({"count_account": "1.2k", "currencies": "usd, gbp", "fiscal_start_month": "july"})
    assert saved == {"count_account": 1200, "currencies": ["USD", "GBP"], "fiscal_start_month": "Jul"}
    a, b = ws.next_run_dir(), ws.next_run_dir()
    assert a.name.endswith("-v1") and b.name.endswith("-v2")
    assert ws.latest_run() == b


class FakeLLM:
    enabled = True

    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, system, user, prompt_version):
        assert "S-001" in user
        return json.loads(json.dumps(self.payload))


def test_llm_output_is_checked_against_the_text():
    sents = split_sentences(sample("01"))
    base = extract(sents)
    payload = {
        "requirements": [{"text": "Rolling 18-month forecast", "categories": ["calculation"],
                          "sentence_ids": ["S-002"], "priority": "must"},
                         {"text": "Invented requirement", "categories": ["calculation"], "sentence_ids": ["S-999"]}],
        "facts": [{"key": "count_entity", "value": 9999, "sentence_ids": ["S-003"]},   # number not in text
                  {"key": "custom_dimensions", "value": ["Customer"], "sentence_ids": ["S-002"]},  # not in text
                  {"key": "user_count", "value": 250, "sentence_ids": ["S-006"]},       # supported
                  {"key": "made_up_key", "value": 1, "sentence_ids": ["S-002"]}],
    }
    dropped = []
    ex = extract_llm(FakeLLM(payload), sents, load_checklist(), base, dropped)
    assert [r.text for r in ex.requirements] == ["Rolling 18-month forecast"]
    assert ex.facts["count_entity"].value == 400  # invented 9999 rejected, extracted value kept
    assert "Customer" not in ex.facts["custom_dimensions"].value
    assert ex.facts["user_count"].value == 250
    assert "made_up_key" not in ex.facts
    assert len(dropped) == 4
