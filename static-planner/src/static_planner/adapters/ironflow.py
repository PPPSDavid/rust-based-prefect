"""Per-compilation IronFlow bindings and persisted task-name conventions."""

import ast


def _reference(expr: ast.expr) -> str | None:
    if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Name):
        return None
    if expr.func.id == "gate":
        label = "gate"
        for kw in expr.keywords:
            if (
                kw.arg == "name"
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, str)
            ):
                label = kw.value.value
        return f"gate:{label}"
    if expr.func.id == "deployment_ref" and expr.args:
        arg = expr.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return f"subflow:{arg.value}"
    return None


class IronFlowBindings:
    def __init__(self) -> None:
        self.refs: dict[str, str] = {}

    def bind(self, name: str, expr: ast.expr) -> str | None:
        ref = self.refs.get(expr.id) if isinstance(expr, ast.Name) else _reference(expr)
        self.refs.pop(name, None)
        if ref is not None:
            self.refs[name] = ref
        elif (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name)
            and expr.func.id == "deployment_ref"
        ):
            return "Non-literal deployment_ref(); fallback required."
        return None

    def resolve(
        self, expr: ast.expr, target: str | None, op: str
    ) -> tuple[str, str] | None:
        ref = self.refs.get(target) if target else _reference(expr)
        if ref is None:
            return None
        if ref.startswith("gate:"):
            return (ref, "gate") if op == "submit" else None
        return ref, op
