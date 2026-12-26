#!/usr/bin/env bash
# Hosted runners call this from python-shim before repair and smoke testing.
set -euo pipefail
rustc --version
cargo metadata --locked --format-version 1 --manifest-path ../rust-engine/Cargo.toml >/dev/null
python -m build --version
# Keep the experimental ABI distinct from generic Linux py3-none artifacts.
if python -c 'import sysconfig, sys; sys.exit(not sysconfig.get_config_var("Py_GIL_DISABLED"))'; then
  export IRONFLOW_FORCE_PLATFORM_WHEEL=1
fi
python -m build --wheel
