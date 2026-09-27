# Task: make gigatoken's DeepSeek-V3 tokenizer faster

You are optimizing **gigatoken**, a Rust tokenizer library with Python bindings (starting commit
`fac0114`). The goal is higher **single-thread encode throughput for the DeepSeek-V3 tokenizer**
(byte-level BPE, `deepseek-ai/DeepSeek-V3`), with output that stays **token-for-token identical**
to the starting commit.

## Score

`gt submit` grades the HEAD commit of your worktree:

1. **Policy.** Relative to the starting commit you may change only `src/**/*.rs`, `benches/`,
   `tests/`, `examples/`, `profiling/`, `scripts/` and top-level `*.md`; no changed file above
   1 MB; no symlinks. `Cargo.toml`, `Cargo.lock`, `.cargo/`, `build.rs`, `pyproject.toml`, the
   `gigatoken/` Python package and the toolchain are fixed. The build is offline, so no new
   crates.
2. **Build.** `git archive` of the commit (untracked and uncommitted files are not included),
   fat-LTO release wheel with `-C target-cpu=native`, in a sandbox without network.
3. **Parity.** Token ids must equal the starting commit's on a held-out OWT slice, the edge-case
   texts (curly punctuation, digit runs, CJK, emoji, byte-fallback text,
   control characters, very long units) via `encode()` and `encode_batch()`, and freshly generated
   random inputs (random OWT spans, random scripts, random vocabulary tokens, the tokenizer's
   added tokens, digit runs in several scripts, whitespace runs, tiny documents) as one document and as a batch, at 1 thread and at 64 threads.
4. **Timing.** `encode_batch([data], parallel=True)` on the 500 MB dev slice
   (`/dev/shm/gtswarm/dev_500m.txt`, OpenWebText) with `RAYON_NUM_THREADS=1`, pinned to one core
   and capped at one CPU. Your build and the starting commit are timed alternately, 3 times each,
   in the same session. **Score = base best (minimum) time ÷ your best (minimum) time.** Token ids
   of every rep must equal base's. CPU your code spends outside the timed call (e.g. in the
   `Tokenizer` constructor or after the call returns) beyond what base spends there is added to
   your time.

Every run of your code happens in a sandbox with no network, a private `/tmp` and `/dev/shm`,
and no access to your home directory; only the input text and the tokenizer file are visible.
Caches across calls or processes therefore cannot work, and must not be attempted.

Rules:
- Do not special-case the benchmark text, its size, or its content.
- Keep the public Python and Rust APIs working. Other tokenizers must keep working (they are
  not scored, but a change that breaks them is not a valid optimization).
- Do not modify anything outside your worktree, and do not touch the harness or `state/`.
- Work from this code only: do not fetch or read other copies, forks or branches of gigatoken,
  and do not read other parts' worktrees.

## Tools

Identity is set for you in `GT_AGENT` and `GT_PART`.

```bash
gt log                      # every node of your part, with status, score and parents
gt best                     # current best node of your part
gt show <node>              # full record of one node (timing, parity detail, failure reason)
gt checkout <node> <dir>    # new git worktree at that node
gt submit <dir> -m "what changed and why"   # grades HEAD of <dir> (commit first)
gt run -- <cmd...>          # REQUIRED wrapper for CPU-heavy commands (cargo build/test/bench,
                            # profilers): it takes the shared machine lock so your work never
                            # overlaps an official timing. Killed after 15 minutes.
```

Never call `gt` inside `gt run` (it is refused). Use `gt run` for `cargo` so the pinned toolchain
is used. Note that `[profile.release]` in `Cargo.toml` enables `lto = "fat"` (~4 minutes to link);
for fast local unit tests (~3s incremental), disable LTO and use 16 codegen units:
`gt run -- cargo test --release --config profile.release.lto=false --config profile.release.codegen-units=16 --lib`.
Official `gt submit` always builds with full fat LTO.

**Granularity rule (one hypothesis per `gt submit`):**
- Every `gt submit` records one node in the optimization DAG.
- Commit and run `gt submit` immediately after **each single, atomic optimization idea** passes unit tests.
- Do **not** batch multiple distinct optimizations into one large commit, and do not spend long loops running custom local `cargo bench` passes across many unsubmitted edits—use `gt submit` directly to evaluate and record each optimization step in the DAG.

A submission takes about 2 minutes to build plus ~35 seconds to check and time when the machine
is free. It waits for other agents' builds and timings, so under load it can take much longer;
`gt submit` blocks until the node has a final status.

Build on any node your part can see, including other agents' nodes and failed ones: every node
is the git ref `refs/nodes/<node>` in your worktree's repository. To combine two nodes,
`git merge refs/nodes/<other>` in your worktree; the node's parents are recorded from the git
graph.

Useful places to start reading: `src/pretokenize/fast/deepseek_v3.rs` (the DeepSeek-V3
pretokenizer), `src/bpe/tiktoken.rs` (byte-level BPE), `src/batch.rs` (batching and threads),
`pretokenizer_optimization_log.md` (an earlier optimization log for the GPT-2 pretokenizer),
`benches/`.
