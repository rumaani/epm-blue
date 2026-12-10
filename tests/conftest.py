from pathlib import Path

import pytest

from epmbp.pipeline import RunInputs, run

GOLDEN = Path(__file__).resolve().parents[1] / "samples" / "golden"


def sample(name: str) -> str:
    return next(GOLDEN.glob(f"{name}*.txt")).read_text()


def run_sample(name: str, answers: dict | None = None, **kw):
    return run(RunInputs(texts=[(name, sample(name))], answers=answers or {}, client_alias="Test",
                         as_of="2026-12-10", **kw))


@pytest.fixture(scope="session")
def epbcs():
    return run_sample("01")


@pytest.fixture(scope="session")
def aso():
    return run_sample("02")


@pytest.fixture(scope="session")
def bso():
    return run_sample("03")
