#!/usr/bin/env bash
# One-time setup on a Linux machine: toolchains under .tools/, then `gt init`
# (base-commit repo, cargo deps, tokenizer file, data slices in /dev/shm, base build, base reference).
#   bash setup.sh                   # full
#   GTS_SKIP_INIT=1 bash setup.sh   # toolchains only
# Needs: bwrap, systemd --user (cgroup v2), git, curl. The machine should be idle during `gt init`.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
TOOLS=$ROOT/.tools
cfg() { python3 -c "import sys; sys.path.insert(0,'$ROOT/harness'); import config; print($1)"; }
TC=$(cfg config.RUST_TOOLCHAIN)
export RUSTUP_HOME=$TOOLS/rustup CARGO_HOME=$TOOLS/cargo RUSTUP_TOOLCHAIN=$TC PATH=$TOOLS/cargo/bin:$HOME/.local/bin:$PATH

command -v bwrap >/dev/null || { echo "bwrap is required"; exit 1; }
if [ ! -x "$CARGO_HOME/bin/rustc" ]; then
  curl -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal --default-toolchain "$TC"
fi
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
if [ ! -x "$TOOLS/venv/bin/python" ]; then
  uv venv -q --python 3.12 "$TOOLS/venv"
fi
VIRTUAL_ENV=$TOOLS/venv uv pip install -q $(cfg "' '.join(config.PY_PINS)")

echo "toolchains: $(rustc --version)"
[ "${GTS_SKIP_INIT:-0}" = 1 ] || GT_ADMIN=1 "$TOOLS/venv/bin/python" "$ROOT/harness/gt.py" init
