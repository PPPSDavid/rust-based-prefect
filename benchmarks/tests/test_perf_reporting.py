from pathlib import Path

from benchmarks import perf_matrix as matrix


def test_same_recipe_seed_across_interpreters(monkeypatch):
    # Simulate the different string hashes of independently spawned workers.
    def capture(salt):
        monkeypatch.setattr(matrix, "hash", lambda _: salt, raising=False)
        seen = []

        def iteration(recipe, seed, warmup):
            seen.append(seed)
            return matrix.RecipeRunSample(
                recipe.name, 0, warmup, seed, 1.0, {}, {}, {}, {}, {}
            )

        monkeypatch.setattr(matrix, "_run_recipe_iteration", iteration)
        matrix._run_recipe_task("small_narrow_few_write_cold", 2, 1, 42)
        return seen

    assert capture(10) == capture(93)
    assert len(set(capture(10))) == 3


def test_summary_omits_local_paths_and_shows_median():
    payload = {"metadata": {}, "aggregates": []}
    report = matrix.build_run_markdown(payload, Path("/private/home/results.json"))
    assert "/private/home" not in report
    assert "Wall median" in report


def test_mixed_reader_failure_reaches_caller(monkeypatch):
    import random
    from unittest.mock import Mock

    import pytest

    def fail(*args):
        raise RuntimeError("reader failed")

    monkeypatch.setattr(matrix, "_measure_read_queries", fail)
    recipe = matrix._recipe_catalog()["medium_narrow_heavy_mixed_warm"]
    with pytest.raises(RuntimeError, match="reader failed"):
        matrix._run_mixed_concurrent(Mock(), [], random.Random(7), {}, {}, recipe, 0, 1)
