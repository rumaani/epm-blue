"""A small, safe expression evaluator for rule conditions.

Rules are data written by people, so they are never passed to eval(). Only comparisons,
boolean logic, membership, literals, names and a few whitelisted functions are allowed.
Unknown names evaluate to None, so a rule about a fact nobody supplied simply doesn't fire.
"""
from __future__ import annotations

import ast
import operator
from typing import Any, Mapping

_CMP = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.In: lambda a, b: a in (b or []), ast.NotIn: lambda a, b: a not in (b or []),
    ast.Is: operator.is_, ast.IsNot: operator.is_not,
}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_FUNCS = {"len": lambda x: len(x or []), "lower": lambda x: (x or "").lower(), "any": any, "all": all,
          "min": min, "max": max, "int": int}


class ExprError(ValueError):
    pass


def evaluate(expr: str, names: Mapping[str, Any]) -> Any:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise ExprError(f"cannot parse rule expression {expr!r}: {e.msg}") from e
    return _ev(tree.body, names)


def check(expr: str) -> None:
    """Validate an expression's shape without evaluating it (used when loading rule packs)."""
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
                                 ast.Compare, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple,
                                 ast.BinOp, ast.Call, *_CMP.keys(), *_BIN.keys())):
            raise ExprError(f"not allowed in rule expressions: {type(node).__name__} in {expr!r}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in _FUNCS):
            raise ExprError(f"only {sorted(_FUNCS)} may be called in {expr!r}")


def _ev(node: ast.AST, names: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("true", "True"):
            return True
        if node.id in ("false", "False"):
            return False
        if node.id in ("none", "None", "null"):
            return None
        return names.get(node.id)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_ev(e, names) for e in node.elts]
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            val: Any = True
            for v in node.values:
                val = _ev(v, names)
                if not val:
                    return val
            return val
        val = False
        for v in node.values:
            val = _ev(v, names)
            if val:
                return val
        return val
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return not _ev(node.operand, names)
        if isinstance(node.op, ast.USub):
            return -_ev(node.operand, names)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _ev(node.left, names), _ev(node.right, names)
        if a is None or b is None:
            return None
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.Compare):
        left = _ev(node.left, names)
        for op, comp in zip(node.ops, node.comparators):
            right = _ev(comp, names)
            fn = _CMP.get(type(op))
            if fn is None:
                raise ExprError(f"operator {type(op).__name__} not allowed")
            try:
                ok = fn(left, right)
            except TypeError:  # e.g. None > 5 -> rule does not fire
                return False
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        args = [_ev(a, names) for a in node.args]
        try:
            return _FUNCS[node.func.id](*args)
        except TypeError:
            return None
    raise ExprError(f"not allowed in rule expressions: {ast.dump(node)[:80]}")
