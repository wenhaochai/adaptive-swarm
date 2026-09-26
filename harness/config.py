"""Single source of truth for paths and protocol constants.

Nothing here is read from the environment except GTS_ROOT (location of this checkout): agents
share the uid, so any GTS_* override would be an override of the protocol.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("GTS_ROOT", Path(__file__).resolve().parent.parent))
STATE = ROOT / "state"   # per-experiment state, gitignored
TOOLS = ROOT / ".tools"  # rustup, cargo, venv

# Code under optimization: gigatoken at commit fac0114. Only this commit (and its ancestors) is
# fetched; nothing else from the remote ever enters the repos.
UPSTREAM_URL = "https://github.com/wenhaochai/gigatoken-rsi.git"
BASE_COMMIT = "fac0114b37120ec8a76362e9ee8e1c742aaafaef"
RUST_TOOLCHAIN = "nightly-2026-09-21"
PY_PINS = ["maturin==1.15.0", "numpy==2.5.3", "awkward==2.14.0", "awkward-cpp==57", "tokenizers==0.23.2",
           "huggingface-hub==1.33.0", "typer==0.27.2"]

# Main benchmark.
TOKENIZER = "deepseek-ai/DeepSeek-V3"
TOKENIZER_JSON_BLOB = "51083c600ec00c7f57ae1af7fef7108c52ce7376"  # HF cache blob name (git sha1) of tokenizer.json
OWT = Path.home() / "data" / "owt_train.txt"
OWT_SIZE = 11_920_511_059
DATA = Path("/dev/shm/gtswarm")
DEV_SLICE = DATA / "dev_500m.txt"          # scored slice: OWT bytes [0, 500 MB); agents may benchmark on it
HELDOUT_SLICE = DATA / "heldout_200m.txt"  # parity slice at OWT offset 7e9
HELDOUT_OFFSET = 7_000_000_000
RUNS = DATA / "runs"                       # sandbox inputs/outputs, one dir per run, deleted after

# Timing protocol.
ST_CORE = 2                      # the timed process is pinned here and capped at one CPU by its cgroup
ST_ROUNDS = 3                    # base/candidate pairs per submission, alternating order (ABBA...)
NOISE_MAX_SIBLING = 0.10         # a rep is redone if ST_CORE's SMT sibling was busier than this ...
NOISE_MAX_CCX = 1.0              # ... or the rest of its L3 domain used more than this many CPUs
NOISE_RETRIES = 3
CHARGE_DEADBAND_S = 0.05         # CPU outside the timed window beyond base's (+ this) is added to the time
FRESH_BYTES = 200_000_000        # `gt verify`: one extra pair on a random OWT slice of this size
MT_THREADS = "64"
BUILD_JOBS = "8"
RUSTFLAGS = "-C target-cpu=native"  # every build, base included, gets the same flags
GT_RUN_MAX_S = 900               # `gt run` commands are killed after this long

# What a submission may change, relative to the base commit. Everything else (Cargo.toml,
# Cargo.lock, .cargo/, build.rs, pyproject.toml, the gigatoken/ Python package, toolchain) is fixed.
ALLOWED_PATHS = r"^(src/.*\.rs|benches/.*|tests/.*|examples/.*|profiling/.*|scripts/.*|[^/]+\.md)$"
MAX_FILE_BYTES = 1_000_000       # no single changed file above 1 MB (no embedded data tables)

# State layout.
REPO = STATE / "repo.git"          # bare repo holding every submitted node of every part (grader only)
PARTS = STATE / "parts"            # one bare repo per part; agents' worktrees hang off these
LEDGER = STATE / "ledger.sqlite"
PKGS = STATE / "pkgs"              # built python packages, one dir per node
BUILDS = STATE / "build"           # git-archive exports, one per node
LOGS = STATE / "logs"              # full build logs
HF = STATE / "hf"                  # private HF cache holding only the tokenizer, mounted read-only
LOCK = STATE / "machine.lock"      # shared = CPU-heavy work (builds, parity); exclusive = timing
GATE = STATE / "machine.gate"
BASE_REF = STATE / "base_ref.json" # base hashes, written by `gt init`

PY = TOOLS / "venv" / "bin" / "python"
MATURIN = TOOLS / "venv" / "bin" / "maturin"


def tool_env() -> dict[str, str]:
    """Environment for harness subprocesses: a whitelist, never the caller's environment."""
    return {
        "PATH": f"{TOOLS / 'cargo' / 'bin'}:{TOOLS / 'venv' / 'bin'}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(Path.home()),
        "LANG": "C.UTF-8",
        "RUSTUP_HOME": str(TOOLS / "rustup"),
        "CARGO_HOME": str(TOOLS / "cargo"),
        "RUSTUP_TOOLCHAIN": RUST_TOOLCHAIN,
        "HF_HOME": str(HF),
        "HF_HUB_OFFLINE": "1",
        "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",  # systemd --user bus (scopes); not passed into sandboxes
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{os.getuid()}/bus",
    }
