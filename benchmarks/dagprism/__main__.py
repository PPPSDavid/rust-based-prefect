"""Offline replay by default. Only --prefect-python starts a local Prefect server."""

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from benchmarks.compare_prefect_vs_ironflow import worker_env

from .cases import PREFECT_VERSION
from .validation import BASELINE, HERE, Record, digest, replay, upstream


def observe(python: Path) -> Record:
    with tempfile.TemporaryDirectory(prefix="dagprism-prefect-") as directory:
        home = Path(directory)
        if os.name != "posix":
            raise RuntimeError("Live worker isolation requires POSIX process groups")
        env = worker_env(home)
        env.update(TMPDIR=directory, HOME=directory)
        with subprocess.Popen(
            [
                str(python.absolute()),
                "-I",
                "-c",
                "import sys; sys.path.insert(0,sys.argv[1]); from benchmarks.dagprism.worker import main; main()",
                str(HERE.parents[1]),
            ],
            cwd=home,
            env=env,
            start_new_session=True,
            stdout=sys.stderr,
        ) as process:
            try:
                if process.wait(timeout=360):
                    raise subprocess.CalledProcessError(
                        process.returncode, process.args
                    )
            except BaseException:
                # Prefect starts its own uvicorn child. Reap the whole group.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise
        cases = json.loads((home / "observed.json").read_text(encoding="utf-8"))
    return {"version": PREFECT_VERSION, "source_sha256": digest(), "cases": cases}


def matrix(observations: Record | None) -> Record:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    live = observations is not None
    probes = replay(observations if live else baseline)
    examples = upstream()
    same = observations == baseline if live else None
    return {
        "prefect": PREFECT_VERSION,
        "mode": "live" if live else "replay",
        "upstream": examples,
        "probes": probes,
        "matches_snapshot": same,
        "passed": all(row["match"] for row in examples)
        and probes["passed"]
        and same is not False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefect-python", type=Path)
    parser.add_argument(
        "--save-observations",
        type=Path,
        help="New JSON file for review, requires a live run",
    )
    args = parser.parse_args()
    if args.save_observations and not args.prefect_python:
        parser.error("--save-observations requires --prefect-python")
    observations = observe(args.prefect_python) if args.prefect_python else None
    if args.save_observations:
        with args.save_observations.open("x", encoding="utf-8") as output:
            print(json.dumps(observations, sort_keys=True, indent=2), file=output)
    result = matrix(observations)
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
