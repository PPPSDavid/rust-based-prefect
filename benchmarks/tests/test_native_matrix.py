from types import SimpleNamespace

import pytest

from benchmarks.native_matrix import validate_native_plane


@pytest.mark.parametrize(
    "failure", ["inactive", "unbound", "wrong_library", "postgres"]
)
def test_native_validation_rejects_fallback(tmp_path, failure):
    library = tmp_path / "release.so"
    library.touch()
    bridge = SimpleNamespace(_lib=SimpleNamespace(_name=str(library)))
    plane = SimpleNamespace(
        _rust_fsm_active=lambda: failure != "inactive",
        _rust_db_bound=failure != "unbound",
        _rust_fsm_bridge=bridge,
        _rust_bridge=bridge,
        _store=SimpleNamespace(
            backend_kind="postgres" if failure == "postgres" else "sqlite"
        ),
    )
    with pytest.raises(RuntimeError):
        validate_native_plane(
            plane, tmp_path / "other.so" if failure == "wrong_library" else library
        )


def test_metadata_tracks_selected_recipe_and_runtime(monkeypatch):
    from dataclasses import asdict

    from benchmarks import perf_matrix

    monkeypatch.delenv("IRONFLOW_BENCHMARK_RELEASE", raising=False)
    monkeypatch.setenv("IRONFLOW_USE_RUST_FSM", "0")
    name = "small_narrow_few_write_cold"
    metadata = perf_matrix.run_suite([name], 1, 0, 42, 1)["metadata"]
    assert metadata["build_profile"] == "unknown"
    assert metadata["rust_fsm_active"] is False
    assert metadata["persistence_backend"] == "sqlite"
    assert metadata["architecture"]
    assert metadata["workload_config"] == {
        name: asdict(perf_matrix._recipe_catalog()[name])
    }
