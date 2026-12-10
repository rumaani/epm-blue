import pytest

from epmbp.expr import ExprError, check, evaluate


def test_basic_logic():
    names = {"platform": "epbcs", "user_count": 250, "mods": ["financials"]}
    assert evaluate("platform == 'epbcs' and user_count >= 200", names)
    assert evaluate("'financials' in mods and len(mods) == 1", names)
    assert not evaluate("platform == 'essbase' or user_count < 10", names)


def test_unknown_names_are_none_and_do_not_fire():
    assert not evaluate("missing_fact > 5", {})
    assert evaluate("(missing_fact or 0) == 0", {})
    assert not evaluate("'x' in missing_list", {})


@pytest.mark.parametrize("bad", ["__import__('os')", "a.b", "open('x')", "[x for x in y]", "lambda: 1"])
def test_rejects_unsafe_expressions(bad):
    with pytest.raises((ExprError, SyntaxError)):
        check(bad)
