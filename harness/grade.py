"""Grading primitives: sandboxed build, sandboxed id runs, parity, timing.

Trust model: agents share the uid, so they can in principle write anything the harness can. The
harness therefore (1) never runs agent code outside a bwrap sandbox that hides $HOME, the data
and the state, with no network and private /tmp and /dev/shm; (2) never trusts anything the code
under test prints or writes except raw token ids, which the parent hashes; (3) takes wall time
from handshake bytes and CPU time from the child's cgroup, which the child cannot leave; (4)
builds only `git archive` of the submitted commit, and only if the diff stays inside the
allow-list. What remains (editing the ledger or harness from an agent shell) is detectable after
the fact: `gt verify` re-grades nodes from their commits.
"""
from __future__ import annotations

import hashlib
import os
import random
import re
import select
import shutil
import statistics
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

import config as C

HARNESS = Path(__file__).resolve().parent
RUNS = C.RUNS


def cpu_list(path: str) -> list[int]:
    out = []
    for part in open(path).read().strip().split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return out


# neighbours of the timing core, read from the machine: its SMT sibling, and the rest of its L3 domain
_CPU = f"/sys/devices/system/cpu/cpu{C.ST_CORE}"
SIBLINGS = [c for c in cpu_list(f"{_CPU}/topology/thread_siblings_list") if c != C.ST_CORE]
L3_OTHERS = [c for c in cpu_list(f"{_CPU}/cache/index3/shared_cpu_list") if c != C.ST_CORE and c not in SIBLINGS]


class HarnessError(Exception):
    """The harness or the machine failed; not the submission's fault."""


# ---------------------------------------------------------------- small helpers
def sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True, env=kw.pop("env", C.tool_env()), **kw)


def git(*args: str, cwd: Path | None = None) -> str:
    r = sh(["git", *args], cwd=cwd)
    if r.returncode != 0:
        raise HarnessError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def digest(*parts: Path | bytes) -> str:
    """blake2b over files or byte strings, each followed by a NUL."""
    h = hashlib.blake2b(digest_size=16)
    for p in parts:
        if isinstance(p, bytes):
            h.update(p)
        else:
            with open(p, "rb") as f:
                while chunk := f.read(1 << 24):
                    h.update(chunk)
        h.update(b"\0")
    return h.hexdigest()


def uv_python_dir() -> Path:
    """The venv's interpreter lives outside the venv (uv-managed, reached through a
    minor-version symlink dir); mount uv's whole python directory."""
    return Path(os.path.realpath(C.PY)).parent.parent.parent


def proc_stat() -> dict[int, tuple[int, int]]:
    out = {}
    with open("/proc/stat") as f:
        for line in f:
            if line.startswith("cpu") and line[3].isdigit():
                name, *v = line.split()
                v = list(map(int, v))
                idle = v[3] + v[4]
                out[int(name[3:])] = (sum(v[:8]), idle)
    return out


def busy(a: dict, b: dict, cpu: int) -> float:
    tot = b[cpu][0] - a[cpu][0]
    return 0.0 if tot <= 0 else 1 - (b[cpu][1] - a[cpu][1]) / tot


# ---------------------------------------------------------------- sandbox
def bwrap_argv(ro: list[Path], rw: list[Path], env: dict[str, str]) -> list[str]:
    home = str(Path.home())
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--tmpfs", "/dev/shm", "--tmpfs", home,
            "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    for p in ro:
        argv += ["--ro-bind", str(p), str(p)]
    for p in rw:
        argv += ["--bind", str(p), str(p)]
    for k, v in env.items():
        argv += ["--setenv", k, v]
    return argv


class Scoped:
    """One command in its own systemd user scope (cgroup): CPU accounting that covers every
    thread and descendant, an optional CPU quota, and a clean kill of everything in it."""

    def __init__(self, argv: list[str], cpus: str, quota: str | None = None, pass_fds=(), cwd="/tmp", hold=False):
        self.unit = f"gt-{uuid.uuid4().hex[:12]}"
        props = ["-p", f"CPUQuota={quota}"] if quota else []
        if hold:  # keep the scope (and its CPU counters) alive after the command exits
            argv = ["sh", "-c", '"$@"; echo "__GT_RC=$?"; exec sleep 86400', "sh", *argv]
        self.p = subprocess.Popen(["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={self.unit}",
                                   *props, "--", "taskset", "-c", cpus, *argv],
                                  env=C.tool_env(), pass_fds=pass_fds, cwd=cwd,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.t0 = time.monotonic()
        self._cg = None

    def cgroup(self) -> Path:
        if self._cg is None:
            for _ in range(200):
                r = sh(["systemctl", "--user", "show", "-p", "ControlGroup", "--value", f"{self.unit}.scope"])
                if r.stdout.strip():
                    self._cg = Path("/sys/fs/cgroup" + r.stdout.strip())
                    break
                time.sleep(0.01)
            else:
                raise HarnessError(f"no cgroup for {self.unit}")
        return self._cg

    def cpu_s(self) -> float:
        for line in open(self.cgroup() / "cpu.stat"):
            if line.startswith("usage_usec"):
                return int(line.split()[1]) / 1e6
        raise HarnessError("no usage_usec")

    def kill(self) -> str:
        sh(["systemctl", "--user", "kill", "--signal=SIGKILL", f"{self.unit}.scope"])
        try:
            out, _ = self.p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            self.p.kill()
            out, _ = self.p.communicate()
        return (out or b"").decode(errors="replace")[-3000:]


def run_child(mode: str, pkg: Path, out: Path, args: list[str], ro: list[Path], cpus: str, threads: str,
              quota: str | None, timeout: float) -> dict:
    """Run measure.py in the sandbox; return handshake times, cgroup CPU at each handshake, noise."""
    out.mkdir(parents=True, exist_ok=True)
    r, w = os.pipe()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LANG": "C.UTF-8", "HF_HOME": str(C.HF),
           "HF_HUB_OFFLINE": "1", "RAYON_NUM_THREADS": threads}
    argv = bwrap_argv([HARNESS, C.TOOLS / "venv", uv_python_dir(), pkg, C.HF, *ro], [out], env)
    argv += [str(C.PY), "-I", str(HARNESS / "measure.py"), mode, "--pkg", str(pkg), "--tokenizer", C.TOKENIZER,
             "--out", str(out), "--ctl", str(w), *args]
    s = Scoped(argv, cpus, quota, pass_fds=(w,))
    os.close(w)
    marks, cpu, stat = {}, {}, {}
    deadline = time.monotonic() + timeout
    try:
        while "W" not in marks:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([r], [], [], left)[0]:
                raise TimeoutError
            b = os.read(r, 1)
            t = time.monotonic()
            if not b:
                break
            k = b.decode()
            if k not in "SEW" or k in marks:
                break
            marks[k] = t
            cpu[k] = s.cpu_s()
            stat[k] = proc_stat()
    except TimeoutError:
        marks["timeout"] = True
    finally:
        os.close(r)
        log = s.kill()
    res = {"marks": {k: v - s.t0 for k, v in marks.items() if k != "timeout"}, "cpu": cpu, "log": log,
           "ok": "W" in marks and ("S" in marks) == (mode == "time")}
    if mode == "time" and res["ok"]:
        a, b = stat["S"], stat["E"]
        res.update(wall=marks["E"] - marks["S"], cpu_pre=cpu["S"], cpu_win=cpu["E"] - cpu["S"],
                   cpu_post=cpu["W"] - cpu["E"], sibling_busy=max((busy(a, b, c) for c in SIBLINGS), default=0.0),
                   ccx_busy=sum(busy(a, b, c) for c in L3_OTHERS))
    if "timeout" in marks:
        res["error"] = f"timeout after {timeout:.0f}s"
    elif not res["ok"]:
        res["error"] = "child exited early:\n" + log
    return res


# ---------------------------------------------------------------- build
def policy_check(repo: Path, sha: str) -> list[str]:
    """Paths changed vs base must match the allow-list; no symlinks, submodules or large files."""
    bad = []
    out = git("--git-dir", str(repo), "diff", "--no-renames", "--raw", "-z", C.BASE_COMMIT, sha)
    fields = [x for x in out.split("\0") if x]
    for meta, path in zip(fields[0::2], fields[1::2]):
        new_mode, status = meta.split()[1], meta.split()[4]
        if not re.match(C.ALLOWED_PATHS, path):
            bad.append(f"{path}: outside the files a submission may change")
        elif new_mode in ("120000", "160000"):
            bad.append(f"{path}: symlinks and submodules are not allowed")
        elif status != "D" and int(git("--git-dir", str(repo), "cat-file", "-s", f"{sha}:{path}")) > C.MAX_FILE_BYTES:
            bad.append(f"{path}: changed files must stay under {C.MAX_FILE_BYTES} bytes")
    return bad


def cargo_config_check(src: Path) -> list[str]:
    """Cargo reads .cargo/config* from every ancestor directory and from CARGO_HOME."""
    bad = []
    for d in [*src.parents, C.TOOLS / "cargo"]:
        for name in (".cargo/config", ".cargo/config.toml") if d != C.TOOLS / "cargo" else ("config", "config.toml"):
            if (d / name).exists():
                bad.append(str(d / name))
    return bad


def build(repo: Path, sha: str, name: str) -> dict:
    """git archive <sha> -> sandboxed fat-LTO maturin build -> validated, unpacked package."""
    src, wheels, pkg = C.BUILDS / name / "src", C.BUILDS / name / "wheels", C.PKGS / name
    base_target = C.STATE / "target" / "base"
    target = base_target if name == "n0000" else C.BUILDS / name / "target"
    for p in (C.BUILDS / name, pkg, *( [base_target] if name == "n0000" else [] )):
        shutil.rmtree(p, ignore_errors=True)
    try:
        src.mkdir(parents=True)
        wheels.mkdir()
        arch = subprocess.run(["git", "--git-dir", str(repo), "archive", sha], capture_output=True, env=C.tool_env())
        if arch.returncode != 0:
            raise HarnessError(f"git archive failed: {arch.stderr.decode()[-500:]}")
        subprocess.run(["tar", "-x", "-m", "-C", str(src)], input=arch.stdout, check=True)
        if bad := cargo_config_check(src):
            raise HarnessError(f"stray cargo config files would affect the build: {bad}")
        if name == "n0000":
            base_target.mkdir(parents=True, exist_ok=True)
        else:
            shutil.copytree(base_target, target, symlinks=True)
        env = {"PATH": f"{C.TOOLS / 'cargo' / 'bin'}:{C.TOOLS / 'venv' / 'bin'}:/usr/bin:/bin", "HOME": str(Path.home()),
               "LANG": "C.UTF-8", "RUSTUP_HOME": str(C.TOOLS / "rustup"), "CARGO_HOME": str(C.TOOLS / "cargo"),
               "RUSTUP_TOOLCHAIN": C.RUST_TOOLCHAIN, "RUSTFLAGS": C.RUSTFLAGS, "CARGO_NET_OFFLINE": "true",
               "CARGO_BUILD_JOBS": C.BUILD_JOBS, "CARGO_TARGET_DIR": str(base_target)}
        argv = bwrap_argv([C.TOOLS / "rustup", C.TOOLS / "venv", uv_python_dir()], [C.TOOLS / "cargo", src, wheels], env)
        argv += ["--bind", str(target), str(base_target), "--chdir", str(src), str(C.MATURIN), "build", "--release",
                 "--offline", "--locked", "--auditwheel", "skip", "--interpreter", str(C.PY), "-o", str(wheels)]
        s = Scoped(argv, "0-63", hold=True)
        lines, rc, cpu = [], None, None
        try:
            for raw in s.p.stdout:
                line = raw.decode(errors="replace")
                if line.startswith("__GT_RC="):
                    rc = int(line.split("=", 1)[1])
                    cpu = s.cpu_s()
                    break
                lines.append(line)
        finally:
            s.kill()
        log = "".join(lines)
        (C.LOGS / "build").mkdir(parents=True, exist_ok=True)
        (C.LOGS / "build" / f"{name}.log").write_text(log)
        res = {"build_s": time.monotonic() - s.t0, "build_cpu_s": cpu}
        whl = sorted(wheels.glob("*.whl"))
        if rc is None:
            raise HarnessError("build process vanished:\n" + log[-2000:])
        if rc != 0 or len(whl) != 1:
            res["error"] = f"build failed (rc={rc}); last lines:\n" + "\n".join(log.splitlines()[-30:])
            return res
        with zipfile.ZipFile(whl[0]) as z:
            names = z.namelist()
            odd = [n for n in names if not re.match(r"^(gigatoken/|gigatoken-[^/]+\.dist-info/)", n) or ".." in n.split("/")]
            if odd:
                res["error"] = f"wheel contains files outside gigatoken/: {odd[:10]}"
                return res
            z.extractall(pkg)
        if name == "n0000":
            for p in list(base_target.rglob("*gigatoken*")):
                if p.exists():
                    shutil.rmtree(p) if p.is_dir() else p.unlink()
        return res
    finally:
        shutil.rmtree(C.BUILDS / name, ignore_errors=True)


# ---------------------------------------------------------------- id runs and parity
def ids_digest(out: Path, stem: str) -> str:
    b, l = out / f"{stem}.bin", out / f"{stem}.len"
    if not b.exists() or not l.exists():
        return "missing"
    return digest(b, l)


def id_run(pkg: Path, tag: str, docs: list[Path], batch: list[Path], edge: bool, threads: str) -> dict[str, str]:
    out = RUNS / tag
    shutil.rmtree(out, ignore_errors=True)
    args = ["--docs", *map(str, docs), "--batch", *map(str, batch)] + (["--edge"] if edge else [])
    res = run_child("ids", pkg, out, args, [*docs, *batch], "0-63", threads, None, 1800)
    if not res["ok"]:
        shutil.rmtree(out, ignore_errors=True)
        return {"error": res["error"][-2000:]}
    stems = [f"doc{i}" for i in range(len(docs))] + (["batch"] if batch else []) + (["edge_single", "edge_batch"] if edge else [])
    d = {s: ids_digest(out, s) for s in stems}
    shutil.rmtree(out, ignore_errors=True)
    return d


def tokenizer_json() -> Path:
    snap = C.HF / "hub" / f"models--{C.TOKENIZER.replace('/', '--')}" / "snapshots"
    return next(snap.iterdir()) / "tokenizer.json"


def added_tokens() -> list[str]:
    import json
    return [t["content"] for t in json.loads(tokenizer_json().read_text())["added_tokens"]]


def utf8_slice(f, off: int, n: int) -> bytes:
    f.seek(off)
    buf = f.read(n + 8)
    s = 0
    while s < 4 and s < len(buf) and buf[s] & 0xC0 == 0x80:
        s += 1
    e = min(n, len(buf))
    while e < len(buf) and buf[e] & 0xC0 == 0x80:
        e += 1
    return buf[s:e]


def vocab_texts() -> list[bytes]:
    """The byte strings of all vocabulary tokens (byte-level BPE alphabet decoded)."""
    import json
    bs = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    cs = bs + [256 + i for i in range(256 - len(bs))]
    bs = bs + [b for b in range(256) if b not in bs]
    dec = {chr(c): b for b, c in zip(bs, cs)}
    vocab = json.loads(tokenizer_json().read_text())["model"]["vocab"]
    return [bytes(dec[ch] for ch in s) for s in vocab if all(ch in dec for ch in s)]


def fuzz_inputs(dst: Path) -> tuple[Path, list[Path]]:
    """Fresh inputs from a secret seed: random OWT spans, random scripts, the tokenizer's added
    tokens, digit runs of several scripts, whitespace runs, edge texts, random vocabulary tokens,
    tiny docs. One big doc plus the same parts as a batch."""
    from edge import DIGITS, EDGE, dense_text
    rng = random.Random(os.urandom(16))
    specials = added_tokens()
    parts: list[bytes] = []
    with open(C.OWT, "rb") as f:
        for _ in range(8):
            parts.append(utf8_slice(f, rng.randrange(0, C.OWT_SIZE - 400_000), rng.randrange(20_000, 300_000)))
    for _ in range(2):
        parts.append(dense_text(rng.randrange(1 << 30), rng.randrange(5_000, 30_000)).encode())
    words = parts[0].decode("utf-8", "ignore").split(" ")[:5000]
    mix = []
    for _ in range(4000):
        x, d = rng.random(), rng.choice(DIGITS)
        mix.append(rng.choice(specials) if x < 0.08 else "".join(rng.choice(d) for _ in range(rng.randrange(1, 40)))
                   if x < 0.16 else rng.choice([" ", "  ", "\n", "\n\n", "\t", " \n "]) * rng.randrange(1, 30)
                   if x < 0.24 else rng.choice(EDGE)[: rng.randrange(1, 200)] if x < 0.30 else rng.choice(words))
    parts.append("".join(mix).encode())
    parts.append("\n\n".join(rng.sample(EDGE, 25)).encode())
    vocab = vocab_texts()
    vtext = b"".join(rng.choice(vocab) + (b" " if rng.random() < 0.3 else b"") for _ in range(30_000))
    parts.append(vtext.decode("utf-8", "replace").encode())  # tokens can be partial UTF-8
    parts += [b"a", b" ", "é".encode(), "😀".encode(), rng.choice(specials).encode()]
    dst.mkdir(parents=True, exist_ok=True)
    order = parts[:]
    rng.shuffle(order)
    big = dst / "fuzz_big.txt"
    big.write_bytes(b"".join(order))
    files = []
    for i, p in enumerate(parts):
        files.append(dst / f"fuzz_{i:02d}.txt")
        files[-1].write_bytes(p)
    return big, files


def parity(pkg: Path, base_pkg: Path, name: str, ref: dict) -> dict:
    """Candidate ids must equal base ids on: the held-out slice, the edge set
    (single and batched), and fresh fuzz inputs (one doc and a batch), at 1 and at 64 threads."""
    fz = RUNS / f"{name}-fuzz-in"
    shutil.rmtree(fz, ignore_errors=True)
    big, parts = fuzz_inputs(fz)
    try:
        want_fz = id_run(base_pkg, f"{name}-base-fz", [big], parts, False, C.MT_THREADS)
        if "error" in want_fz:
            raise HarnessError("base failed on fuzz inputs: " + want_fz["error"])
        bad = {}
        for threads in ("1", C.MT_THREADS):
            got = id_run(pkg, f"{name}-t{threads}", [C.HELDOUT_SLICE, big], parts, True, threads)
            if "error" in got:
                bad[f"t{threads}"] = got["error"]
                continue
            want = {"doc0": ref["heldout"], "doc1": want_fz["doc0"], "batch": want_fz["batch"],
                    "edge_single": ref["edge_single"], "edge_batch": ref["edge_batch"]}
            names = {"doc0": "held-out slice", "doc1": "fuzz document",
                     "batch": "fuzz batch", "edge_single": "edge texts via encode()", "edge_batch": "edge texts via encode_batch()"}
            diff = [names[k] for k in want if got.get(k) != want[k]]
            if diff:
                bad[f"t{threads}"] = "token ids differ from base on: " + ", ".join(diff)
        return bad
    finally:
        shutil.rmtree(fz, ignore_errors=True)


# ---------------------------------------------------------------- timing
def time_one(pkg: Path, tag: str, file: Path) -> dict:
    """One timed encode on the pinned core, retried while the core's neighbours are busy."""
    tries = []
    for _ in range(C.NOISE_RETRIES + 1):
        out = RUNS / tag
        shutil.rmtree(out, ignore_errors=True)
        res = run_child("time", pkg, out, ["--file", str(file)], [file], str(C.ST_CORE), "1", "100%", 900)
        if not res["ok"]:
            shutil.rmtree(out, ignore_errors=True)
            return {"error": res["error"][-2000:], "tries": tries}
        res["hash"] = ids_digest(out, "ids")
        shutil.rmtree(out, ignore_errors=True)
        res.pop("log", None)
        tries.append({k: res[k] for k in ("wall", "sibling_busy", "ccx_busy")})
        if res["sibling_busy"] <= C.NOISE_MAX_SIBLING and res["ccx_busy"] <= C.NOISE_MAX_CCX:
            break
        res["noisy"] = True
    res["tries"] = tries
    return res


def time_pair(pkg: Path, base_pkg: Path, name: str, file: Path, rounds: int) -> dict:
    """Base and candidate alternate (ABBA...) on the same file in the same session. Score time =
    wall of the encode + any CPU the candidate spends outside the window beyond base's."""
    b, c = [], []
    for r in range(rounds):
        for who in (("b", "c") if r % 2 == 0 else ("c", "b")):
            res = time_one(base_pkg if who == "b" else pkg, f"{name}-{who}{r}", file)
            if "error" in res:
                return {"error": f"{'base' if who == 'b' else 'candidate'} run failed: {res['error']}", "who": who}
            (b if who == "b" else c).append(res)
    if len({x["hash"] for x in b}) != 1:
        raise HarnessError("base produced different ids across reps")
    pre_b = statistics.median(x["cpu_pre"] for x in b)
    post_b = statistics.median(x["cpu_post"] for x in b)
    for x in c:
        x["charge"] = max(0.0, x["cpu_pre"] - pre_b - C.CHARGE_DEADBAND_S) + max(0.0, x["cpu_post"] - post_b - C.CHARGE_DEADBAND_S)
        x["t"] = x["wall"] + x["charge"]
    nbytes = file.stat().st_size
    tb, tc = statistics.median(x["wall"] for x in b), statistics.median(x["t"] for x in c)
    keep = ("wall", "cpu_pre", "cpu_win", "cpu_post", "sibling_busy", "ccx_busy", "tries", "noisy", "charge")
    return {"base_hash": b[0]["hash"], "cand_hashes": sorted({x["hash"] for x in c}),
            "base_mbps": nbytes / tb / 1e6, "cand_mbps": nbytes / tc / 1e6, "speedup": tb / tc,
            "base": [{k: x.get(k) for k in keep} for x in b], "cand": [{k: x.get(k) for k in keep} for x in c]}


def fresh_slice(dst: Path) -> Path:
    rng = random.Random(os.urandom(16))
    with open(C.OWT, "rb") as f:
        data = utf8_slice(f, rng.randrange(0, C.OWT_SIZE - C.FRESH_BYTES - 16), C.FRESH_BYTES)
    dst.write_bytes(data)
    return dst
