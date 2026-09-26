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
| agent | one subagent conversation (`TypeName="self"`, `Model="inherit"`) |
| root agent | top-level agent of a part; may both edit/submit code directly and dispatch subagents (does not count toward the part's subagent slot cap $n$) |
| standard swarm@$n$ | root agent + up to $n$ concurrent leaf subagents (`gt slot` cap $n$), one shared part |
| recursive swarm@$n$ (3 layers) | root agent → L1 (may fork L2) → L2 (may fork L3) → L3, up to $n$ concurrent subagents across L1–L3 enforced via `gt slot`, one shared part |
| pass@$k$ | $k$ independent agents on $k$ isolated parts (`p1`…`pk`) |
| pass@$m$ × swarm@$n$ | $m$ independent swarms of subagent cap $n = k/m$ on $m$ isolated parts |
| adaptive@$k$ | starts as pass@$k$; at each score threshold, stops the lagging half of parts and doubles the subagent slot cap of the kept parts ($8\times 1 \to 4\times 2 \to 2\times 4 \to 1\times 8$), which run as 3-layer recursive swarms |
| $t_{\text{mid}}$ | single-agent swarm time to reach $S(t) = 0.5$ |

## Experiment matrix (E3 and E4)

| exp | system | budget $k$ | parts $\times$ cap | runs | purpose |
|---|---|---|---|---|---|
| E3 | single agent | 1 | $1 \times 1$ | 1+ | log-sigmoid S-curve, $t_{\text{mid}}$, uncontended $c_{\text{eval}}$ |
| E3 | standard swarm@2, @4, @8 | 2, 4, 8 | $1 \times n$ | 1+ each | best score vs $t / t_{\text{mid}}$, speedup $g_x$ vs $n$ |
| E3 | recursive swarm@4, @8 (3 layers) | 4, 8 | $1 \times n$ | 1+ each | recursive handoff vs central dispatch at the same cap $n$ |
| E4 | pass@8 | 8 | $8 \times 1$ | 1+ | arena: independent exploration |
| E4 | pass@4 × recursive@2 | 8 | $4 \times 2$ | 1+ | arena: mixed |
| E4 | pass@2 × recursive@4 | 8 | $2 \times 4$ | 1+ | arena: mixed |
| E4 | adaptive@8 | 8 | $8\times 1 \to 4\times 2 \to 2\times 4 \to 1\times 8$ | 1+ | halving parts at thresholds $\theta_1, \theta_2, \theta_3$ vs best fixed structure |

(`standard@8` and `recursive@8` from E3 serve as the $1 \times 8$ points in E4.)

Every run uses the same model (`inherit`), runs one system at a time on the machine, and lets the
agent(s) optimize until they judge no further worthwhile optimization remains (with a 3-hour
wall-clock safety ceiling). All 10 configurations are first run once to obtain the full E3 + E4
curves before optional additional replicas.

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
3. **Concurrency cap**: All agents use the built-in `self` subagent type without separate role
   definition files. In standard and recursive swarms, the part's root agent may both edit/submit
   code and dispatch subagents; the root agent does not count toward the part's subagent cap $n$,
   while every dispatched subagent must first claim a slot via `gt slot + <child> <n>` (which
   rejects spawns beyond $n$ active subagents) and release it via `gt slot - <child>` when finished.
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
