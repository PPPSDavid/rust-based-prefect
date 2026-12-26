"""Verify native execution before timing each perf-matrix plane."""

import os
import platform
import subprocess
import tempfile
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any

from prefect_compat import control_plane_registry
from prefect_compat.runtime import InMemoryControlPlane


def close_plane(plane: InMemoryControlPlane) -> None:
    """Close SQLite + native engine resources (Windows-safe tempdir teardown)."""
    conn = getattr(plane, "_sqlite_conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    bridge = getattr(plane, "_rust_fsm_bridge", None)
    handle = int(getattr(plane, "_rust_fsm_handle", 0) or 0)
    if bridge is not None and handle:
        try:
            bridge.engine_free(handle)
        except Exception:
            pass
        try:
            setattr(plane, "_rust_fsm_handle", 0)
        except Exception:
            pass


def validate_native_plane(plane: Any, library: Path) -> None:
    if not plane._rust_fsm_active():
        raise RuntimeError("Release benchmark requires an active Rust FSM")
    if plane._store.backend_kind != "sqlite" or not plane._rust_db_bound:
        raise RuntimeError("Release benchmark requires Rust bound to SQLite")
    for bridge in (plane._rust_fsm_bridge, plane._rust_bridge):
        if bridge is None or Path(bridge._lib._name).resolve() != library.resolve():
            raise RuntimeError(
                f"Release benchmark requires the Cargo library {library}"
            )


def benchmark_plane(history_path: str | None) -> InMemoryControlPlane:
    plane = InMemoryControlPlane(history_path=history_path)
    if library := os.getenv("IRONFLOW_BENCHMARK_RELEASE"):
        try:
            validate_native_plane(plane, Path(library))
        except Exception:
            close_plane(plane)
            raise
    return plane


def runtime_metadata(plane: Any) -> dict[str, Any]:
    release = bool(os.getenv("IRONFLOW_BENCHMARK_RELEASE"))
    try:
        version = subprocess.check_output(
            ["rustc", "--version"],
            cwd=Path(__file__).resolve().parents[1] / "rust-engine",
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        if release:
            raise
        version = "unknown"
    return {
        "rust_version": version,
        "architecture": platform.machine(),
        "build_profile": "release" if release else "unknown",
        "persistence_backend": plane._store.backend_kind,
        "rust_fsm_active": bool(plane._rust_fsm_active()),
    }


def resolve_cli_paths(args: Any) -> Any:
    if cwd := os.getenv("IRONFLOW_BENCHMARK_CWD"):
        for key in ("out_json", "out_md", "baseline", "candidate"):
            if hasattr(args, key):
                setattr(args, key, str(Path(cwd) / getattr(args, key)))
    return args


@contextmanager
def sample_directory(prefix: str):
    # Rust read connections can retain Windows file handles until process exit.
    # The release runner removes its private cwd after all worker processes exit.
    directory = (
        nullcontext(tempfile.mkdtemp(prefix=prefix, dir=Path.cwd()))
        if os.name == "nt" and os.getenv("IRONFLOW_BENCHMARK_CWD")
        else tempfile.TemporaryDirectory(prefix=prefix)
    )
    with directory as td, ExitStack() as cleanup:
        previous = control_plane_registry._CONTROL_PLANE
        try:
            yield td, cleanup
        finally:
            control_plane_registry._CONTROL_PLANE = previous
