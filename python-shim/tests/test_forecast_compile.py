from __future__ import annotations

import textwrap

from prefect_compat.decorators import flow, task
from prefect_compat.forecast_compile import _compile_forecast_for_flow


@task
def inc(x: int) -> int:
    return x + 1


@task
def dbl(x: int) -> int:
    return x * 2


@flow
def sample_wide_flow(n: int) -> int:
    first = inc.submit(n)
    mapped = dbl.map(range(n), wait_for=[first])
    return sum(f.result() for f in mapped)


def test_compile_forecast_reads_flow_function_body():
    info = _compile_forecast_for_flow(sample_wide_flow, "sample_wide_flow")
    manifest = info["manifest"]

    assert info["source"] == "forecast"
    assert info["fallback_required"] is False
    assert len(manifest["nodes"]) == 2
    assert info["forecast"]["task_count"] == 2


def test_compile_forecast_handles_decorated_source_string():
    source = textwrap.dedent(
        """
        @flow
        def demo(n: int) -> int:
            a = inc.submit(n)
            b = dbl.submit(a, wait_for=[a])
            return b.result()
        """
    )
    from dagprism import compile_and_forecast

    out = compile_and_forecast(source, flow_name="demo")
    assert len(out["manifest"]["nodes"]) == 2
    assert out["diagnostics"]["fallback_required"] is False


def test_checkout_forecast_without_editable_install():
    """The project directory is also named dagprism and can mask the package."""
    import subprocess
    import sys
    from pathlib import Path

    program = """
import sys
from pathlib import Path
sys.path = [p for p in sys.path if Path(p).resolve() != Path("dagprism/src").resolve()]
sys.path[:0] = ["python-shim/src", "."]
from prefect_compat.forecast_compile import _compile_forecast_for_flow_uncached
result = _compile_forecast_for_flow_uncached(
    lambda: None, "demo", source="def demo(): return inc.submit(1)"
)
assert result["source"] == "forecast", result
assert result["forecast"]["task_count"] == 1
"""
    subprocess.run(
        [sys.executable, "-I", "-c", program],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )
