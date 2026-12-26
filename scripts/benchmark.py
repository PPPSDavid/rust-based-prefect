"""Run perf_matrix with the locked release engine from this checkout."""

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.test import ROOT, build_engine, test_environment  # noqa: E402


def main() -> int:
    try:
        library = build_engine(release=True)
        env = test_environment(library)
        env.pop("IRONFLOW_DATABASE_URL", None)
        env.pop("IRONFLOW_HISTORY_PATH", None)
        env.update(
            IRONFLOW_USE_RUST_FSM="1",
            IRONFLOW_BENCHMARK_CWD=str(Path.cwd()),
            IRONFLOW_BENCHMARK_RELEASE=str(library),
            PYTHONHASHSEED="0",
        )
        # The shim opens data/ironflow_ui.db during import. Keep that file
        # private until all child processes have released their SQLite handles.
        with tempfile.TemporaryDirectory(prefix="ironflow-benchmark-") as directory:
            return subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "benchmarks/perf_matrix.py"),
                    *sys.argv[1:],
                ],
                cwd=directory,
                env=env,
            ).returncode
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
