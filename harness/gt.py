#!/usr/bin/env python3
"""gt: the one command agents and orchestrators use.

  gt checkout <node> <dir>      new git worktree at a node of your part; commit your work there
  gt submit <dir> -m MSG        grade HEAD of <dir> (policy, build, parity, timing); records one DAG node
  gt log                        nodes of your part (GT_PART), oldest first
  gt best                       best scored node of your part
  gt show <node>                one node of your part in full
  gt run -- CMD...              run a CPU-heavy command under the shared machine lock (never overlaps
                                an official timing); killed after GT_RUN_MAX_S
  gt slot [+ AGENT CAP | - [AGENT]]
                                list, claim (up to CAP) or release an active-agent slot in GT_PART
Orchestrator only (GT_ADMIN=1):
  gt init                       one-time: repos, data, tokenizer, base build, base reference
  gt reset                      clear nodes, events and part repos back to n0000 (keeps base build)
  gt watch [--max-wall S] [--theta X]
                                stream completed nodes until wall limit or best speedup >= X
  gt log --all | gt export [--out FILE] | gt verify <node>...

Identity comes from GT_AGENT (who) and GT_PART (which independent group); both must match
^[A-Za-z0-9_-]{1,40}$. Agents of one part see and build on each other's nodes; parts are isolated.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402
import grade as G  # noqa: E402
from grade import HarnessError, git  # noqa: E402

NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
IN_PROGRESS = ("allocated", "building", "checking", "timing")
RESUBMITTABLE = ("harness_error", "abandoned")


# ---------------------------------------------------------------- ledger
SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY, part TEXT, agent TEXT, parents TEXT, commit_sha TEXT, msg TEXT, pid INTEGER,
  status TEXT, t_submit REAL, t_done REAL, speedup REAL, detail TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, t0 REAL, t1 REAL, agent TEXT, part TEXT, node TEXT,
  kind TEXT, info TEXT
);
"""


def db() -> sqlite3.Connection:
    con = sqlite3.connect(C.LEDGER, timeout=120, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def event(kind: str, t0: float, node: str | None = None, **info) -> None:
    """Wall-clock spans of every gt call and every phase of a submission (docs/EXPERIMENTS.md, Time)."""
    db().execute("INSERT INTO events (t0, t1, agent, part, node, kind, info) VALUES (?,?,?,?,?,?,?)",
                 (t0, time.time(), os.environ.get("GT_AGENT"), os.environ.get("GT_PART"), node, kind,
                  json.dumps(info) if info else None))


def update(con: sqlite3.Connection, nid: str, **kw) -> None:
    cols = ", ".join(f"{k} = ?" for k in kw)
    con.execute(f"UPDATE nodes SET {cols} WHERE id = ?", (*kw.values(), nid))


def visible(con: sqlite3.Connection, part: str | None) -> list[sqlite3.Row]:
    if part is None:
        return con.execute("SELECT * FROM nodes ORDER BY rowid").fetchall()
    return con.execute("SELECT * FROM nodes WHERE part = ? OR part = '*' ORDER BY rowid", (part,)).fetchall()


def live_commits(con) -> dict[str, str]:
    """commit -> node, for nodes that block resubmitting the same commit. In-progress nodes whose
    submitting process is gone are marked abandoned first."""
    for r in con.execute(f"SELECT id, pid FROM nodes WHERE status IN {IN_PROGRESS}").fetchall():
        try:
            os.kill(r["pid"], 0)
        except (ProcessLookupError, TypeError):
            update(con, r["id"], status="abandoned", t_done=time.time())
    return {r["commit_sha"]: r["id"] for r in con.execute(
        f"SELECT id, commit_sha FROM nodes WHERE commit_sha IS NOT NULL AND status NOT IN {RESUBMITTABLE}")}


# ---------------------------------------------------------------- identity, lock, integrity
def identity() -> tuple[str, str]:
    agent, part = os.environ.get("GT_AGENT", ""), os.environ.get("GT_PART", "")
    if not NAME.match(agent) or not NAME.match(part):
        raise SystemExit("set GT_AGENT and GT_PART (letters, digits, _ and -, at most 40)")
    return agent, part


def admin() -> None:
    if os.environ.get("GT_ADMIN") != "1":
        raise SystemExit("orchestrator-only command")


@contextlib.contextmanager
def machine_lock(exclusive: bool):
    """Shared: builds, parity, `gt run`. Exclusive: official timing. A timer holds the gate while
    it waits, so no new shared holder can slip in and starve it. Yields the acquire time."""
    if os.environ.get("GT_LOCK_HELD") == "1":
        raise SystemExit("gt cannot be called from inside `gt run` (it would deadlock the machine)")
    C.STATE.mkdir(parents=True, exist_ok=True)
    with open(C.GATE, "a") as g, open(C.LOCK, "a") as lk:
        fcntl.flock(g, fcntl.LOCK_EX)
        fcntl.flock(lk, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        if not exclusive:
            fcntl.flock(g, fcntl.LOCK_UN)
        try:
            yield time.time()
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)
            if exclusive:
                fcntl.flock(g, fcntl.LOCK_UN)


def base_ref() -> dict:
    return json.loads(C.BASE_REF.read_text())


def integrity(ref: dict) -> None:
    """Harness code, tokenizer file and data slices must be exactly what `gt init` recorded."""
    changed = G.sh(["git", "-C", str(C.ROOT), "diff", "--name-only", ref["harness_commit"], "--", "harness", "bin"])
    if changed.returncode != 0 or changed.stdout.strip():
        raise HarnessError(f"harness changed since init: {changed.stdout.strip()[:300] or changed.stderr[:300]}")
    extra = [x for x in G.sh(["git", "-C", str(C.ROOT), "ls-files", "--others", "--", "harness", "bin"]).stdout.split()
             if "__pycache__" not in x]
    if extra:
        raise HarnessError(f"untracked files in the harness: {extra[:10]}")
    if G.sh(["git", "hash-object", str(G.tokenizer_json())]).stdout.strip() != C.TOKENIZER_JSON_BLOB:
        raise HarnessError("tokenizer.json in state/hf changed since init")
    for key, path in (("dev_digest", C.DEV_SLICE), ("heldout_digest", C.HELDOUT_SLICE)):
        if not path.exists() or G.digest(path) != ref[key]:
            raise HarnessError(f"{path} missing or changed since init")


def part_repo(part: str) -> Path:
    """Per-part bare repo, so `git log --all` in an agent's worktree shows only its own part."""
    p = C.PARTS / f"{part}.git"
    with open(C.STATE / "parts.lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if not (p / "HEAD").exists():
            git("init", "-q", "--bare", str(p))
            git("--git-dir", str(p), "fetch", "-q", str(C.REPO), "refs/nodes/n0000:refs/nodes/n0000")
    return p


# ---------------------------------------------------------------- init
def hf_edge_digest() -> str:
    """HF `tokenizers` ids of the edge set, in the digest format measure.py's outputs are hashed in."""
    import numpy as np
    from tokenizers import Tokenizer
    from edge import EDGE
    hf = Tokenizer.from_file(str(G.tokenizer_json()))
    ids = [hf.encode(t, add_special_tokens=False).ids for t in EDGE]
    return G.digest(np.asarray([i for x in ids for i in x], dtype=np.uint32).tobytes(),
                    np.asarray([len(x) for x in ids], dtype=np.int64).tobytes())


def cmd_init(a) -> None:
    admin()
    if C.LEDGER.exists():
        raise SystemExit("already initialized; start from an empty state/")
    if git("-C", str(C.ROOT), "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("commit the harness first: gt init records its commit")
    for d in (C.STATE, C.PKGS, C.LOGS, C.DATA, C.PARTS, C.BUILDS):
        d.mkdir(parents=True, exist_ok=True)
    # only the base commit and its ancestors: never any branch or later commit of the fork
    git("init", "-q", "--bare", str(C.REPO))
    git("--git-dir", str(C.REPO), "fetch", "-q", C.UPSTREAM_URL, f"{C.BASE_COMMIT}:refs/nodes/n0000")
    tmp = C.BUILDS / "fetch"
    tmp.mkdir()
    arch = subprocess.run(["git", "--git-dir", str(C.REPO), "archive", C.BASE_COMMIT], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(tmp)], input=arch.stdout, check=True)
    r = G.sh(["cargo", "fetch", "--locked"], cwd=tmp)  # every later build is offline
    shutil.rmtree(tmp)
    if r.returncode != 0:
        raise SystemExit("cargo fetch failed: " + r.stderr[-2000:])
    # the tokenizer, into a private HF cache that sandboxes mount read-only
    r = G.sh([str(C.PY), "-c", "import sys; from huggingface_hub import hf_hub_download as d; "
              "[d(sys.argv[1], f) for f in ('tokenizer.json', 'tokenizer_config.json', 'config.json')]", C.TOKENIZER],
             env=C.tool_env() | {"HF_HUB_OFFLINE": "0"})
    if r.returncode != 0 or G.sh(["git", "hash-object", str(G.tokenizer_json())]).stdout.strip() != C.TOKENIZER_JSON_BLOB:
        raise SystemExit("tokenizer download failed or tokenizer.json is not the pinned blob: " + r.stderr[-1000:])
    if C.OWT.stat().st_size != C.OWT_SIZE:
        raise SystemExit(f"unexpected size for {C.OWT}")
    with open(C.OWT, "rb") as f:
        for path, off, n in ((C.DEV_SLICE, 0, 500_000_000), (C.HELDOUT_SLICE, C.HELDOUT_OFFSET, 200_000_000)):
            path.write_bytes(G.utf8_slice(f, off, n))
    with machine_lock(False):
        b = G.build(C.REPO, C.BASE_COMMIT, "n0000")
        if "error" in b:
            raise SystemExit(b["error"])
        # base ids on the fixed inputs: identical at 1 and 64 threads, and equal to HF on the edge set
        runs = [G.id_run(C.PKGS / "n0000", f"init-t{t}", [C.HELDOUT_SLICE, C.DEV_SLICE], [], True, t)
                for t in ("1", C.MT_THREADS)]
    if any("error" in x for x in runs) or runs[0] != runs[1]:
        raise SystemExit(f"base ids failed or differ between 1 and 64 threads: {runs}")
    ids, hf = runs[0], hf_edge_digest()
    if not ids["edge_single"] == ids["edge_batch"] == hf:
        raise SystemExit("base does not match HF tokenizers on the edge set")
    ref = {"commit": C.BASE_COMMIT, "tokenizer": C.TOKENIZER, "harness_commit": git("-C", str(C.ROOT), "rev-parse", "HEAD"),
           "heldout": ids["doc0"], "dev": ids["doc1"], "edge_single": ids["edge_single"], "edge_batch": ids["edge_batch"],
           "dev_digest": G.digest(C.DEV_SLICE), "heldout_digest": G.digest(C.HELDOUT_SLICE),
           "build_s": b["build_s"], "build_cpu_s": b["build_cpu_s"]}
    C.BASE_REF.write_text(json.dumps(ref, indent=2))
    db().execute("INSERT INTO nodes (id, part, agent, parents, commit_sha, msg, status, t_submit, t_done, speedup) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)", ("n0000", "*", "base", "[]", C.BASE_COMMIT, "base (upstream fac0114)",
                                                   "scored", time.time(), time.time(), 1.0))
    print(C.BASE_REF.read_text())


# ---------------------------------------------------------------- agent commands
def parents_of(head: str, wt: Path, known: dict[str, str]) -> list[str]:
    """Nearest submitted ancestors of HEAD (any status), without redundant (ancestor) entries."""
    graph = {}
    for line in git("log", "--format=%H %P", head, cwd=wt).splitlines():
        h, *ps = line.split()
        graph[h] = ps
    seen, stack, found = set(), list(graph.get(head, [])), set()
    while stack:
        h = stack.pop()
        if h in seen:
            continue
        seen.add(h)
        if h in known:
            found.add(h)
        else:
            stack.extend(graph.get(h, []))
    if len(found) > 1:
        found = set(git("merge-base", "--independent", *sorted(found), cwd=wt).split())
    return sorted(known[h] for h in found)


def cmd_checkout(a) -> None:
    _, part = identity()
    row = db().execute("SELECT * FROM nodes WHERE id = ?", (a.node,)).fetchone()
    if row is None or row["commit_sha"] is None or row["part"] not in ("*", part):
        raise SystemExit(f"no node {a.node} in part {part}")
    dst = Path(a.dir).resolve()
    git("--git-dir", str(part_repo(part)), "worktree", "add", "-q", "--detach", str(dst), row["commit_sha"])
    print(f"{dst} at {a.node} ({row['commit_sha'][:10]}). Commit your changes there, then: gt submit {dst} -m '...'")


def cmd_submit(a) -> None:
    agent, part = identity()
    if os.environ.get("GT_LOCK_HELD") == "1":
        raise SystemExit("gt cannot be called from inside `gt run`")
    wt = Path(a.dir).resolve()
    prepo = part_repo(part)
    if Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=wt)).resolve() != prepo.resolve():
        raise SystemExit(f"{wt} is not a worktree of part {part}; create it with gt checkout")
    if git("status", "--porcelain", "--untracked-files=no", cwd=wt):
        raise SystemExit("uncommitted changes in tracked files: commit first (gt grades the HEAD commit, nothing else)")
    head = git("rev-parse", "HEAD", cwd=wt)
    con = db()
    con.execute("BEGIN IMMEDIATE")
    live = live_commits(con)
    parents = parents_of(head, wt, live)
    vis = {r["id"] for r in visible(con, part)}
    err = f"HEAD is already node {live[head]}" if head in live else \
        None if parents and set(parents) <= vis else f"HEAD must descend from nodes of your part; nearest: {parents}"
    if err:
        con.execute("ROLLBACK")
        raise SystemExit(err)
    nid = f"n{con.execute('SELECT COUNT(*) FROM nodes').fetchone()[0]:04d}"
    con.execute("INSERT INTO nodes (id, part, agent, parents, commit_sha, msg, pid, status, t_submit) VALUES (?,?,?,?,?,?,?,?,?)",
                (nid, part, agent, json.dumps(parents), head, a.m, os.getpid(), "allocated", time.time()))
    con.execute("COMMIT")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    detail: dict = {}

    def finish(status: str, speedup: float | None = None) -> None:
        update(con, nid, status=status, t_done=time.time(), speedup=speedup, detail=json.dumps(detail))
        t = detail.get("timing", {})
        print(json.dumps({"node": nid, "parents": parents, "status": status, "speedup": speedup,
                          "cand_mbps": t.get("cand_mbps"), "base_mbps": t.get("base_mbps"), "why": detail.get("why")},
                         indent=2))

    def phase(kind: str, exclusive: bool, fn):
        t0 = time.time()
        with machine_lock(exclusive) as t1:
            out = fn()
        event(kind, t0, nid, started=t1)
        return out

    try:
        ref = base_ref()
        integrity(ref)
        git("--git-dir", str(prepo), "update-ref", f"refs/nodes/{nid}", head)
        git("--git-dir", str(C.REPO), "fetch", "-q", str(prepo), f"refs/nodes/{nid}:refs/nodes/{nid}")
        if bad := G.policy_check(C.REPO, head):
            detail["why"] = bad
            return finish("policy_rejected")
        update(con, nid, status="building")
        detail["build"] = b = phase("build", False, lambda: G.build(C.REPO, head, nid))
        if "error" in b:
            detail["why"] = b.pop("error")
            return finish("build_failed")
        update(con, nid, status="checking")
        pkg, base_pkg = C.PKGS / nid, C.PKGS / "n0000"
        if bad := phase("parity", False, lambda: G.parity(pkg, base_pkg, nid, ref)):
            detail["why"] = bad
            return finish("parity_failed")
        update(con, nid, status="timing")
        detail["timing"] = tp = phase("timing", True, lambda: G.time_pair(pkg, base_pkg, nid, C.DEV_SLICE, C.ST_ROUNDS))
        if "error" in tp:
            detail["why"] = tp["error"]
            return finish("run_failed")
        if tp["base_hash"] != ref["dev"]:
            raise HarnessError("base ids on the dev slice changed since init")
        if tp["cand_hashes"] != [ref["dev"]]:
            detail["why"] = "token ids differ from base on the scored slice (in at least one rep)"
            return finish("parity_failed")
        finish("scored", tp["speedup"])
    except BaseException as ex:  # noqa: BLE001 - every exit path leaves a final status
        detail["why"] = f"{type(ex).__name__}: {ex}"
        detail["traceback"] = traceback.format_exc()[-4000:]
        finish("harness_error" if isinstance(ex, Exception) else "abandoned")
        if not isinstance(ex, HarnessError):
            raise
    finally:
        if con.execute("SELECT status FROM nodes WHERE id = ?", (nid,)).fetchone()["status"] != "scored":
            shutil.rmtree(C.PKGS / nid, ignore_errors=True)


def fmt(r: sqlite3.Row) -> str:
    sp = f"{r['speedup']:.3f}x" if r["speedup"] else "-"
    par = ",".join(json.loads(r["parents"] or "[]")) or "-"
    return f"{r['id']}  {r['status']:<15} {sp:>8}  parents={par:<12} {r['agent'] or '':<10} {(r['msg'] or '')[:70]}"


def cmd_log(a) -> None:
    if a.all:
        admin()
    for r in visible(db(), None if a.all else identity()[1]):
        print(fmt(r))


def cmd_best(a) -> None:
    rows = [r for r in visible(db(), identity()[1]) if r["status"] == "scored"]
    print(fmt(max(rows, key=lambda r: r["speedup"])))


def cmd_show(a) -> None:
    r = db().execute("SELECT * FROM nodes WHERE id = ?", (a.node,)).fetchone()
    if r is None or (os.environ.get("GT_ADMIN") != "1" and r["part"] not in ("*", identity()[1])):
        raise SystemExit(f"no node {a.node} in your part")
    d = dict(r)
    d["detail"] = json.loads(d["detail"] or "null")
    print(json.dumps(d, indent=2))


def cmd_run(a) -> None:
    agent, part = identity()
    if not a.argv:
        raise SystemExit("usage: gt run -- CMD...")
    t0, te = time.time(), C.tool_env()
    env = te | {"PATH": f"{C.ROOT / 'bin'}:{te['PATH']}", "CARGO_NET_OFFLINE": "true",
                "CARGO_BUILD_JOBS": C.BUILD_JOBS, "RUSTFLAGS": C.RUSTFLAGS, "GT_LOCK_HELD": "1",
                "GT_AGENT": agent, "GT_PART": part}
    with machine_lock(False) as t1:
        p = subprocess.Popen(a.argv, env=env, start_new_session=True)
        try:
            rc = p.wait(timeout=C.GT_RUN_MAX_S)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            time.sleep(5)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGKILL)
            print(f"[gt] killed after {C.GT_RUN_MAX_S}s", file=sys.stderr)
            rc = 124
    event("run", t0, started=t1, argv=a.argv[:20], rc=rc)
    sys.exit(rc)


def cmd_slot(a) -> None:
    caller, part = identity()
    con = db()
    con.execute("BEGIN IMMEDIATE")
    active: set[str] = set()
    for r in con.execute("SELECT agent, kind FROM events WHERE part = ? AND kind IN ('slot+', 'slot-') ORDER BY id", (part,)):
        active.add(r["agent"]) if r["kind"] == "slot+" else active.discard(r["agent"])
    now = time.time()
    if a.op == "+":
        if len( a.args ) != 2 or not NAME.match(a.args[0]) or not a.args[1].isdigit():
            con.execute("ROLLBACK")
            raise SystemExit("usage: gt slot + <agent> <cap>")
        who, cap = a.args[0], int(a.args[1])
        if who not in active and len(active) >= cap:
            con.execute("ROLLBACK")
            raise SystemExit(f"part {part} is at its agent cap ({len(active)}/{cap}): {' '.join(sorted(active))}")
        con.execute("INSERT INTO events (t0, t1, agent, part, kind, info) VALUES (?,?,?,?,?,?)",
                    (now, now, who, part, "slot+", json.dumps({"by": caller, "cap": cap})))
        active.add(who)
    elif a.op == "-":
        who = a.args[0] if a.args else caller
        con.execute("INSERT INTO events (t0, t1, agent, part, kind, info) VALUES (?,?,?,?,?,?)",
                    (now, now, who, part, "slot-", json.dumps({"by": caller})))
        active.discard(who)
    elif a.op is not None:
        con.execute("ROLLBACK")
        raise SystemExit("usage: gt slot [+ <agent> <cap> | - [agent]]")
    con.execute("COMMIT")
    print(f"{len(active)}: {' '.join(sorted(active))}")


def cmd_export(a) -> None:
    admin()
    con = db()
    rows = [dict(r) for r in visible(con, None)]
    for r in rows:
        r["parents"] = json.loads(r["parents"] or "[]")
        r["detail"] = json.loads(r["detail"] or "null")
    events = [dict(r) for r in con.execute("SELECT * FROM events ORDER BY id")]
    txt = json.dumps({"base": base_ref(), "nodes": rows, "events": events}, indent=1)
    Path(a.out).write_text(txt) if a.out else print(txt)


def cmd_verify(a) -> None:
    """Re-grade nodes from their commits: fresh build, parity, more timing rounds, plus one pair on
    a random OWT slice. For the final numbers and to detect ledger tampering or dev-slice overfit."""
    admin()
    ref, con = base_ref(), db()
    integrity(ref)
    base_pkg, fresh = C.PKGS / "n0000", C.RUNS / "verify-fresh.txt"
    for nid in a.nodes:
        r = con.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()
        if r is None or not r["commit_sha"]:
            print(json.dumps({"node": nid, "error": "unknown node"}))
            continue
        name = f"verify-{nid}"
        res: dict = {"node": nid, "ledger_speedup": r["speedup"], "policy": G.policy_check(C.REPO, r["commit_sha"])}
        with machine_lock(False):
            b = G.build(C.REPO, r["commit_sha"], name)
            res["parity"] = b.get("error", "")[-1000:] or G.parity(C.PKGS / name, base_pkg, name, ref) or "ok"
        if res["parity"] == "ok":
            C.RUNS.mkdir(parents=True, exist_ok=True)
            G.fresh_slice(fresh)
            try:
                with machine_lock(True):
                    tp = G.time_pair(C.PKGS / name, base_pkg, name, C.DEV_SLICE, a.rounds)
                    fp = G.time_pair(C.PKGS / name, base_pkg, name + "-fresh", fresh, 1)
            finally:
                fresh.unlink(missing_ok=True)
            res |= {k: tp.get(k) for k in ("speedup", "cand_mbps", "base_mbps", "error")}
            res["dev_ids_ok"] = tp.get("cand_hashes") == [ref["dev"]]
            res["fresh_speedup"], res["fresh_ids_ok"] = fp.get("speedup"), fp.get("cand_hashes") == [fp.get("base_hash")]
        shutil.rmtree(C.PKGS / name, ignore_errors=True)
        print(json.dumps(res))


def cmd_reset(a) -> None:
    admin()
    integrity(base_ref())
    for d in (C.PARTS, C.BUILDS, C.LOGS):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(C.RUNS, ignore_errors=True)
    for p in C.PKGS.iterdir():
        if p.name != "n0000":
            shutil.rmtree(p, ignore_errors=True)
    for ref in git("--git-dir", str(C.REPO), "for-each-ref", "--format=%(refname)", "refs/nodes").splitlines():
        if ref != "refs/nodes/n0000":
            git("--git-dir", str(C.REPO), "update-ref", "-d", ref)
    now, con = time.time(), db()
    con.execute("DELETE FROM nodes WHERE id != 'n0000'")
    con.execute("DELETE FROM events")
    con.execute("DELETE FROM sqlite_sequence WHERE name = 'events'")
    con.execute("UPDATE nodes SET t_submit = ?, t_done = ? WHERE id = 'n0000'", (now, now))
    print("reset to n0000")


def cmd_watch(a) -> None:
    admin()
    t0, seen = time.time(), {"n0000"}
    while True:
        con = db()
        rows = visible(con, None)
        best = max((r["speedup"] or 1.0 for r in rows if r["status"] == "scored"), default=1.0)
        for r in rows:
            if r["id"] not in seen and r["status"] not in IN_PROGRESS:
                seen.add(r["id"])
                print(json.dumps({"t_wall": round(time.time() - t0, 1), "node": r["id"], "part": r["part"],
                                  "agent": r["agent"], "status": r["status"], "speedup": r["speedup"],
                                  "best": round(best, 4)}), flush=True)
        if a.theta is not None and best >= a.theta:
            by_part: dict[str, tuple[float, float, str]] = {}
            for r in rows:
                if r["part"] != "*" and r["status"] == "scored" and r["speedup"] is not None:
                    cur = (r["speedup"], -(r["t_done"] or 0.0), r["id"])
                    if r["part"] not in by_part or cur > by_part[r["part"]]:
                        by_part[r["part"]] = cur
            ranked = [{"part": p, "best": s, "node": nid}
                      for p, (s, _, nid) in sorted(by_part.items(), key=lambda kv: kv[1], reverse=True)]
            print(json.dumps({"event": "threshold", "theta": a.theta, "t_wall": round(time.time() - t0, 1),
                              "best": round(best, 4), "parts": ranked}), flush=True)
            return
        if time.time() - t0 >= a.max_wall:
            print(json.dumps({"event": "max_wall", "t_wall": round(time.time() - t0, 1), "best": round(best, 4)}),
                  flush=True)
            return
        time.sleep(5)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init"); p.set_defaults(f=cmd_init)
    p = sub.add_parser("reset"); p.set_defaults(f=cmd_reset)
    p = sub.add_parser("watch"); p.add_argument("--max-wall", type=float, default=3600); p.add_argument("--theta", type=float)
    p.set_defaults(f=cmd_watch)
    p = sub.add_parser("checkout"); p.add_argument("node"); p.add_argument("dir"); p.set_defaults(f=cmd_checkout)
    p = sub.add_parser("submit"); p.add_argument("dir"); p.add_argument("-m", required=True); p.set_defaults(f=cmd_submit)
    p = sub.add_parser("log"); p.add_argument("--all", action="store_true"); p.set_defaults(f=cmd_log)
    p = sub.add_parser("best"); p.set_defaults(f=cmd_best)
    p = sub.add_parser("show"); p.add_argument("node"); p.set_defaults(f=cmd_show)
    p = sub.add_parser("run"); p.add_argument("argv", nargs=argparse.REMAINDER); p.set_defaults(f=cmd_run)
    p = sub.add_parser("slot"); p.add_argument("op", nargs="?"); p.add_argument("args", nargs="*"); p.set_defaults(f=cmd_slot)
    p = sub.add_parser("export"); p.add_argument("--out"); p.set_defaults(f=cmd_export)
    p = sub.add_parser("verify"); p.add_argument("nodes", nargs="+"); p.add_argument("--rounds", type=int, default=C.ST_ROUNDS)
    p.set_defaults(f=cmd_verify)
    a = ap.parse_args()
    if a.command == "run" and a.argv[:1] == ["--"]:
        a.argv = a.argv[1:]
    t0 = time.time()
    try:
        a.f(a)
    finally:
        if a.command not in ("init", "reset", "watch", "run", "slot") and C.LEDGER.exists():
            event(a.command, t0, getattr(a, "node", None))


if __name__ == "__main__":
    main()

