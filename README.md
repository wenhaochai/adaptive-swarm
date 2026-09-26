# gigatoken-swarm

A real, CPU-only optimization task for measuring how agent-swarm structures scale, following
[Predictable Swarm Scaling](https://wenhaochai.com/blogs/predictable-swarm-scaling.html).

**Task:** make [gigatoken](https://github.com/marcelroed/gigatoken) (commit `fac0114`) encode
faster with the DeepSeek-V3 byte-level BPE tokenizer, keeping every token id identical.
The agent-facing description is [TASK.md](TASK.md), and the experiment plan (including how
time is measured) is [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md).

## Layout

```
harness/config.py        paths and protocol constants (frozen; no env overrides)
harness/gt.py            the CLI and ledger: checkout / submit / log / best / show / run / slot;
                         admin: init / reset / watch / export / verify
harness/grade.py         sandboxed build, parity and timing
harness/measure.py       runs inside the sandbox; only produces token ids and handshake bytes
harness/edge.py          edge-case texts (data only)
bin/gt                   PATH wrapper
setup.sh                 one-time setup
TASK.md                  agent-facing task description
docs/EXPERIMENTS.md      experiment plan and how time is measured
state/                   per-experiment state (gitignored): repos, ledger, builds, logs, HF cache
```

## Setup

```bash
bash setup.sh      # rust nightly + pinned venv in .tools/, then gt init
export PATH=$PWD/bin:$PATH
```

Needs `bwrap` and a systemd user session (cgroup v2). `gt init` fetches only the base commit,
pre-fetches cargo deps, downloads the tokenizer file into `state/hf`, builds the base and checks it
against HF `tokenizers` on the edge texts. Base is timed in every submission, not at init. Inputs: OpenWebText train text at `~/data/owt_train.txt` (11,920,511,059 bytes);
slices go to `/dev/shm/gtswarm`.

## Protocol

Agents share the uid, so the grader never trusts the code under test: every run of agent code is
in a bwrap sandbox ($HOME, state and data hidden, no network, private /tmp and /dev/shm) inside
its own systemd scope (cgroup). The child only writes token ids; the parent hashes them and takes
wall time from handshake bytes and CPU time from the cgroup.

- **Node** = one `gt submit`, recorded in `state/ledger.sqlite` with parents (nearest submitted
  ancestors in the git graph, redundant ones removed, so merges give multi-parent nodes), agent,
  part, times, status and score. Statuses: `scored`, `policy_rejected`, `build_failed`,
  `parity_failed`, `run_failed`, `harness_error` (not the agent's fault; resubmittable),
  `abandoned` (submitter died; detected automatically). `gt export` dumps nodes and events as JSON.
- **Part** = an independent group (one pass@k replica, one sub-swarm). Each part has its own bare
  repo under `state/parts/`; `gt log/best/show` are restricted to the caller's part.
- **Policy:** only `src/**/*.rs`, `benches/`, `tests/`, `examples/`, `profiling/`, `scripts/` and
  top-level `*.md` may change; files under 1 MB; no symlinks.
- **Build:** `git archive` of the commit, fat-LTO wheel, `RUSTFLAGS=-C target-cpu=native` for every
  node (base too), offline, `--locked`; the wheel may contain only `gigatoken/`.
- **Parity (all must equal base):** 200 MB held-out slice, edge texts via `encode()` and
  `encode_batch()`, fresh secret-seed fuzz inputs (one doc and a batch; OWT spans, edge texts,
  digit runs of 9 scripts, random vocabulary tokens, added tokens), at 1 and 64 threads; plus every timed rep on the dev slice.
- **Score:** 500 MB dev slice, `RAYON_NUM_THREADS=1`, pinned to core 2 and capped at one CPU
  (`CPUQuota=100%`). Base and candidate alternate 3+3 times in the same session (exclusive
  machine lock). Candidate time = encode wall + CPU spent outside the call beyond base's.
  Score = best (minimum) base time ÷ best (minimum) candidate time (matching gigatoken's
  benchmark standard). A rep is redone (up to 3 times) if core 2's SMT sibling or its CCX was busy.
- **Integrity:** each submit checks that the harness is unchanged since init and that the
  tokenizer file and data slices match their recorded digests. `gt verify <nodes>` re-grades nodes
  from their commits plus one pair on a fresh random 200 MB OWT slice (used for
  final numbers and to detect ledger tampering or dev-slice overfitting).

## Baseline (AMD EPYC 7B13, Zen 3, 32C/64T, 120 GB)

On the 500 MB dev slice at 1 thread, base `fac0114` encodes at ≈ 238 MB/s with rep-to-rep spread
within ±1%. Confounds are listed in [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md).
