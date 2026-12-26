"""Install the staged wheel in a clean venv and record its verified digest."""

import hashlib
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check_version(version: str, ref: str) -> None:
    if ref.startswith("refs/tags/") and ref != f"refs/tags/v{version}":
        raise ValueError(f"Release tag {ref} does not match VERSION {version}")


def record_digest(wheel: Path) -> None:
    with wheel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    line = f"{digest}  {wheel.name}"
    print(line)
    wheel.with_suffix(".whl.sha256").write_text(line + "\n", newline="\n")


def verify(wheel: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "venv"
        venv.create(env, with_pip=True)
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run(
            [python, "-I", "-m", "pip", "install", wheel], cwd=tmp, check=True
        )
        subprocess.run(
            [python, "-I", ROOT / "scripts/smoke_wheel.py", tmp], cwd=tmp, check=True
        )


def main() -> None:
    print(os.getenv("GITHUB_SHA"), sys.version, flush=True)
    check_version((ROOT / "VERSION").read_text().strip(), os.getenv("GITHUB_REF", ""))
    subprocess.run([sys.executable, ROOT / "scripts/check_version_sync.py"], check=True)
    wheels = sorted((ROOT / "python-shim/wheelhouse").glob("*.whl"))
    if not wheels:
        raise SystemExit("No staged wheels")
    if sys.argv[1:] == ["--cibuildwheel-tested"]:
        # cibuildwheel has already run smoke_wheel.py inside each target interpreter.
        for wheel in wheels:
            record_digest(wheel)
    else:
        (wheel,) = wheels
        verify(wheel)
        record_digest(wheel)


if __name__ == "__main__":
    main()
