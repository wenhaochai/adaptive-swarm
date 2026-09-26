# Experiments

Empirical counterpart of *Predictable Swarm Scaling*
(https://wenhaochai.com/blogs/predictable-swarm-scaling.html) on a real optimization task:
single-thread DeepSeek-V3 encode throughput of gigatoken (see `TASK.md`, protocol in `README.md`).
Every submission is a DAG node (`gt export`), so each run yields both a best-score curve and an
exploration DAG in the same format as the blog's.

## Mapping to the blog

| Blog | Here |
|---|---|
| step | one `gt submit` (build + parity + timing), a node in `state/ledger.sqlite` |
| DAG edge | git parentage between commits (merges give multi-parent nodes) |
| raw score | `speedup` = base best (minimum) time ÷ candidate best (minimum) time across 3 alternating pairs on the 500 MB dev slice (`n0000` = 1.000) |
| normalised best score $S(t) \in [0, 1]$ | $(\max_{t_i \le t} \text{speedup}_i - 1) / (\text{speedup}_{\max} - 1)$, where $\text{speedup}_{\max}$ is the best verified speedup across all runs |
| coverage | not used; this is an optimization task |
| agent | one subagent conversation (`Model="inherit"`) |
| coordinator | top-level dispatcher for a part; does no code edits or submissions of its own |
| standard swarm@$n$ | coordinator + up to $n$ concurrent leaf workers (`enable_subagent_tools=False`), one shared part |
| recursive swarm@$n$ (3 layers) | coordinator → L1 (may fork L2) → L2 (may fork L3) → L3 (`enable_subagent_tools=False`), concurrency cap $n$ enforced via `gt slot`, one shared part |
| pass@$k$ | $k$ independent leaf workers on $k$ isolated parts (`p1`…`pk`) |
| pass@$m$ × swarm@$n$ | $m$ independent swarms of cap $n = k/m$ on $m$ isolated parts |
| adaptive@$k$ | starts as pass@$k$; at each score threshold, stops the lagging half of parts and moves their agent budget into the kept parts, which run as 3-layer recursive swarms |
| $t_{\text{mid}}$ | median single-agent swarm time to reach $S(t) = 0.5$ |

## Experiment matrix (E3 and E4)

| exp | system | budget $k$ | parts $\times$ cap | runs | purpose |
|---|---|---|---|---|---|
| E3 | single agent | 1 | $1 \times 1$ | 3 | log-sigmoid S-curve, $t_{\text{mid}}$, uncontended $c_{\text{eval}}$, run-to-run spread |
| E3 | standard swarm@2, @4, @8 | 2, 4, 8 | $1 \times n$ | 2 each | best score vs $t / t_{\text{mid}}$, speedup $g_x$ vs $n$, coordinator load |
| E3 | recursive swarm@4, @8 (3 layers) | 4, 8 | $1 \times n$ | 2 each | recursive handoff vs central coordinator at the same cap $n$ |
| E4 | pass@8 | 8 | $8 \times 1$ | 2 | arena: independent exploration |
| E4 | pass@4 × recursive@2 | 8 | $4 \times 2$ | 2 | arena: mixed |
| E4 | pass@2 × recursive@4 | 8 | $2 \times 4$ | 2 | arena: mixed |
| E4 | adaptive@8 | 8 | $8\times 1 \to 4\times 2 \to 2\times 4 \to 1\times 8$ | 2 | halving parts at thresholds $\theta_1, \theta_2, \theta_3$ vs best fixed structure |

(`standard@8` and `recursive@8` from E3 serve as the $1 \times 8$ points in E4.)

Every run uses the same model (`inherit`), the same active swarm-time target $T = 45\text{ min}$
(about 10–12 single-agent steps), and runs one system at a time on the machine.

## Time

The blog's x-axis is task time. On a single 32C/64T VM, wall-clock time mixes in single-machine
artifacts that are not part of the swarm model: waiting for the exclusive timing lock, L3/memory
contention when several builds overlap, and turns where an agent is idle waiting for a message or
background command. Everything is recorded raw and the clocks are computed deterministically from
the exported ledger and transcripts.

### What is recorded

| source | what | where |
|---|---|---|
| `gt` events | every `gt` call (`t0`, `t1`, `agent`, `part`, `node`, `kind`); per submission phase (`build`, `parity`, `timing`) and `gt run`: lock-queued time `t0`, lock-acquired time `started`, end time `t1`, plus build CPU-seconds; `slot+` and `slot-` transitions | `state/ledger.sqlite` table `events`, `gt export` |
| agent transcripts | every step with ISO timestamp; every tool call with `Created At` / `Completed At`; subagent invocations and message sends | per-conversation `transcript.jsonl` |
| run manifest | run id, system type, conversation id ↔ `GT_AGENT` / `GT_PART` mapping, halving events | `state/run_manifest.json` per run |

### Per-agent partition of wall time

Each agent's wall timeline from spawn to exit is partitioned into disjoint intervals:

- **think**: model generation (from the end of the previous step / wakeup to the planner response).
- **work**: non-waiting tool calls (`view_file`, `replace_file_content`, `write_to_file`, git
  commands, `gt log/best/show/checkout/slot`, and `gt run` from lock acquisition `started` to `t1`).
- **eval**: `gt submit`, split into *queue* ($\sum (\text{started} - t_0)$ across `build`, `parity`,
  `timing`) and *service* ($\sum (t_1 - \text{started})$).
- **idle**: waiting for a background command, lock queue, subagent, or incoming message.

### Clocks

1. **Wall clock**: recorded for reference only.
2. **Active time of one agent**: $\text{think} + \text{work} + c_{\text{eval}}$ per submission,
   with idle and lock-queue time counted as zero.
   - **Primary ($c_{\text{eval}}$ = fixed uncontended cost)**: each phase (`build`, `parity`,
     `timing`) that runs in a submission is charged the median uncontended service time measured in
     the single-agent E3 runs ($\approx 105\text{ s}$ build + $6\text{ s}$ parity + $30\text{ s}$
     timing $\approx 141\text{ s}$ for a `scored` node; failed submissions pay for the phases they
     ran). This removes single-VM build contention from the time axis while charging every attempt.
   - **Sensitivity**: also reported with actual service time $(t_1 - \text{started})$ and with
     $c_{\text{eval}} = 0$ (think + work only).
3. **Swarm time (the x-axis)**: a causal virtual clock $\tau$.
   - Each agent $a$ starts at $\tau_a = 0$ (root) or $\tau_{\text{parent}}(t_{\text{spawn}})$ when
     spawned/dispatched, and advances by its own active time.
   - Whenever $a$ uses information produced by $b$ — checks out or commits on top of or merges a
     node of $b$, or receives a message / result from $b$ — $\tau_a \leftarrow \max(\tau_a, \tau_b)$.
   - A node's completion time is $\tau(\text{node}) = \tau_a$ at the end of its `gt submit`.
   - Both the *lower bound* (explicit DAG parents, merges, checkouts, messages) and the *upper
     bound* (additionally treating each `gt log`/`best`/`show` as reading all nodes visible in the
     part at that instant) are reported.
4. **Compute**: sum of active time across all agents of the system.

## Settled protocol choices

1. **Model**: `inherit` for all agents and subagents.
2. **Policy (`ALLOWED_PATHS`)**: `Cargo.toml`, `Cargo.lock`, `.cargo/`, `pyproject.toml`, and the
   `gigatoken/` Python wrapper remain frozen. Every build copies `state/target/base` (precompiled
   third-party crates with `gigatoken` stripped) into an isolated build target directory and
   compiles only `gigatoken` (`~105 s`).
3. **Concurrency cap**: Leaf workers (`worker` in single/pass@$k$/standard, `r_l3` in recursive)
   are defined with `enable_subagent_tools=False`. In standard and recursive swarms, any agent
   spawning a worker must first claim a slot via `gt slot + <child> <cap>`, and release it via
   `gt slot - <child>` when the worker finishes.
4. **Adaptive thresholds**: Let $G_{\text{ref}} = \max_{\text{E3}}(\text{speedup}) - 1$ be the best
   speedup gain observed across E3. In E4, `adaptive@8` halves active parts when the leading part's
   best speedup first reaches $\theta_1 = 1 + 0.50\,G_{\text{ref}}$,
   $\theta_2 = 1 + 0.65\,G_{\text{ref}}$, and $\theta_3 = 1 + 0.80\,G_{\text{ref}}$ (matching the
   blog's $0.50, 0.65, 0.80$ levels for 3 halvings: $8\times 1 \to 4\times 2 \to 2\times 4 \to 1\times 8$).
5. **Initial information**: `TASK.md` gives no pre-computed profile; agents profile and localize
   bottlenecks themselves via `gt run`.
6. **Host isolation**: `/tmp/gigatoken*` clones are removed; other `~/gigatoken-*` directories on
   the machine are `chmod 000` for the duration of the experiments; the agent runtime server and
   daemon processes are pinned to CPUs `8-31,40-63` so timing core 2's L3 domain (`0-7,32-39`) stays
   quiet.

## Known confounds

- **Single-VM serialization**: official timing holds an exclusive lock (~30 s per submission), so at
  $k = 8$ wall-clock duration stretches even though lock-queue time is excluded from the causal
  clock. Queueing and service durations are logged per phase and reported alongside the causal
  curves.
- **Single benchmark task**: the blog averages 16 synthetic DAGs; here run-to-run variance is
  measured across repeated runs on one real codebase.
