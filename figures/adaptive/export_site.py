"""Data for the website's Experiments page exps/adaptive-swarm.html: every E3/E4/E5 run of the gigatoken swarm study.

Input: the results branch (default origin/results/e6-baselines), read with git show, so nothing is checked out:
results/summary.json, results/<run>/export.json (nodes and harness events), results/<run>/verify.jsonl (post-run
re-checks) and results/<run>/run_manifest.json (stage times, where recorded).
Output: <website>/assets/data/adaptive-swarm.js, window.ADAPTIVE_SWARM = {runs: [...]}, one entry per run:
  id, setup (single, standard@n, recursive@n, pass@8, pass4xrec2, pass2xrec4, adaptive, rev, diamond1, diamond2,
  diamond3), rep (1, 2, ...), agents, n (submissions, merges included), best (final best speedup), curve (best so far
  against the submission index: the points where it changes, then [n, best]), lock (mean seconds a submission waited
  for the timing lock), hours (agent time: wall time with gaps over 30 minutes between events removed), segs (for the
  adaptive runs: the part structure in order, each with the active minute and the submission index where it began),
  last (the active minute of the last submission), and for the runs in DAG_RUNS dag ([parent submission indices,
  agent, speedup or None] per submission, 0 being the original); and pending: the runs in PENDING not yet in the
  results, as {id, setup, agents, state} with state queued or planned.

Rules:
- Submissions are the run's nodes other than the original n0000, in the order they were submitted; merges count.
- A speedup counts once the node is scored. A node whose post-run re-check failed parity (verify.jsonl) does not
  count: e5_standard2_r3's n0020 failed the held-out fuzz checks, so that run ends at n0019 (1.587x).
- Part structure: from the harness slot events (an agent joins a part with a cap, or leaves it), reconstructed with
  tmp topo.py and written out in SEGS below with the active minute of each reorganization. The diamond v3 runs keep
  all agents in one part and split by files, so their stages come from run_manifest.json (r1) and from the stage node
  ranges of docs/DIAMOND_ADAPTIVE_DESIGN.md section 4 (r2, r3).
With a commit map (old new per line, as git filter-repo writes it), each run also carries code: the public commit of
the harness it ran (export.json base.harness_commit, mapped).
usage: python3 figures/adaptive/export_site.py [<website repo>] [<results ref>] [<commit map>]
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT.parent / 'wenhaochai.github.io')
REF = sys.argv[2] if len(sys.argv) > 2 else 'origin/results/e6-baselines'
CODE = dict(l.split()[:2] for l in Path(sys.argv[3]).read_text().splitlines()[1:]) if len(sys.argv) > 3 else {}
GAP = 1800   # seconds: a longer stretch with no harness event is not agent time
DAG_RUNS = {'e4_diamond_v3_adaptive8_r3'}   # the run whose full commit DAG the page's opening example draws: the adaptive run with the highest final speedup (1.983x)


def show(path):
    r = subprocess.run(['git', '-C', str(ROOT), 'show', f'{REF}:{path}'], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


# runs the page shows as queued or planned (rows of its experiment record, and the curves its placeholder figures wait
# for) until they appear in results/summary.json: the E6 batch and the single agent to 64 submissions (owner, 2026-10-13)
PENDING = [(f'e6_{k}_r{i}', 'queued') for k in ('coral', 'forkflush', 'sla') for i in (1, 2, 3)] + \
          [(f'e5_standard8_r{i}', 'queued') for i in (2, 3, 4)] + [('e7_single_long_r1', 'planned')]


def setup_of(run, mode):
    """The page's setup of a run, or None for a name not matched below (the page does not show it)."""
    for key in ('coral', 'forkflush', 'sla'):
        if run.startswith(f'e6_{key}'):
            return key
    if run.startswith('e7_single_long'):   # one agent with no 3-hour limit, run to 64 submissions
        return 'single_long'
    if run.startswith('e3_single'):
        return 'single'
    if run == 'e6_diamond_adaptive8_12h':   # schedule E's layouts without its task notes (E6), drawn with E
        return 'diamond3'
    for key, name in (('pass8', 'pass@8'), ('pass4_rec2', 'pass4xrec2'), ('pass2_rec4', 'pass2xrec4'),
                      ('diamond_v3', 'diamond3'), ('diamond_v2', 'diamond2'), ('diamond_adaptive', 'diamond1'),
                      ('rev_adaptive', 'rev'), ('adaptive8', 'adaptive')):
        if key in run:
            return name
    for kind in ('standard', 'recursive'):
        if kind in run:
            digits = ''.join(c for c in run.split(kind)[1].split('_')[0] if c.isdigit())
            return f'{kind}@{int(digits)}' if digits else None
    return None


# (active minute, structure) per reorganization, from the slot events; 'node' starts a stage at that node's submission
SEGS = {
    'e4_adaptive8_r1': [(0, '8x1'), (59.3, '4x2'), (162.8, '2x4')],
    'e4_rev_adaptive8_r1': [(0, '1x8'), (45.3, '2x4'), (131.4, '4x2'), (169.2, '8x1')],
    'e4_rev_adaptive8_r2': [(0, '1x8'), (66.9, '2x4'), (119.3, '4x2'), (183.4, '8x1')],
    'e4_diamond_adaptive8_r1': [(0, '1x8'), (76.6, '4x2'), (109.9, '2x4'), (167.3, '1x8')],
    'e4_diamond_v2_adaptive8_r1': [(0, '1x8'), (84.7, '2x4'), (127.6, '1x8')],
    'e4_diamond_v2_adaptive8_r2': [(0, '1x8'), (66.2, '2x4'), (122.8, '1x8')],
    'e4_diamond_v2_adaptive8_r3': [(0, '1x8'), (84.1, '2x4'), (114.1, '1x8')],
    'e4_diamond_v3_adaptive8_r1': 'manifest',
    'e4_diamond_v3_adaptive8_r2': [(0, '1x8'), ('n0017', '2x4'), ('n0040', '1x8')],
    'e4_diamond_v3_adaptive8_r3': [(0, '1x8'), ('n0014', '2x4'), ('n0028', '1x8')],
    'e6_diamond_adaptive8_12h': 'stages',
}
# runs drawn only up to a submission (owner, 2026-10-12): from submission 81 e6_diamond_adaptive8_12h timed the
# unchanged original up to 40% slower on a busy machine (n0081 2.525x in the ledger, 1.831x on re-check)
CUT = {'e6_diamond_adaptive8_12h': 80}
# a submission whose base (the unchanged original, timed in the same session) ran more than 10% below the run's median
# base throughput was timed on a busy machine, and its speedup does not count (2026-10-14 at 15%, for the Adaptive Swarm conclusion): e5_standard8_r3 timed
# base at 0.58-0.80 of its median at 14 submissions, which put a raw 2.477x in the ledger against 1.907x for its best
# submission on a quiet machine (verify.jsonl: fresh 1.571x for the 2.477x node). 0.90 since 2026-10-16: e5_standard8_r4
# timed base at 0.87 of its median for n0040, a ledger 2.019x that verify.jsonl puts at 1.782x dev; no other run changes
BUSY = 0.90
# runs with results on the branch but no row in results/summary.json yet: (run_id, mode, budget_agents)
EXTRA = []


def iso(s):
    import datetime
    return datetime.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()


def run_entry(run, mode, budget):
    ex = json.loads(show(f'results/{run}/export.json'))
    nodes, events = ex['nodes'], ex['events']
    t0 = nodes[0]['t_submit']
    ts = sorted([t0] + [e['t0'] for e in events] + [n['t_submit'] for n in nodes if n['t_submit']])
    gaps = [(a, b - a) for a, b in zip(ts, ts[1:]) if b - a > GAP]
    active = lambda t: (t - t0 - sum(g for a, g in gaps if a < t)) / 60   # noqa: E731
    bad = set()
    for line in (show(f'results/{run}/verify.jsonl') or '').splitlines():
        rec = json.loads(line)
        for nid, v in (rec.items() if 'parity' not in rec else [(rec.get('node'), rec)]):
            if isinstance(v, dict) and v.get('parity') not in (None, 'ok'):
                bad.add(nid)
    subs = sorted((n for n in nodes if n['id'] != 'n0000'), key=lambda n: n['t_submit'])
    if run in CUT:
        subs = subs[:CUT[run]]
    base = lambda n: ((n.get('detail') or {}).get('timing') or {}).get('base_mbps') if isinstance(n.get('detail'), dict) else None  # noqa: E731
    bases = sorted(b for b in map(base, subs) if b)
    med = bases[len(bases) // 2] if bases else None
    busy = {n['id'] for n in subs if med and base(n) and base(n) < BUSY * med}
    best, curve = 1.0, [[0, 1.0]]
    for i, n in enumerate(subs, 1):
        s = n.get('speedup')
        if n.get('status') == 'scored' and s is not None and n['id'] not in bad | busy and s > best:
            best = s
            curve.append([i, round(s, 4)])
    curve.append([len(subs), round(best, 4)])
    waits = [json.loads(e['info'])['started'] - e['t0'] for e in events if e['kind'] == 'timing' and e.get('info')
             and 'started' in json.loads(e['info'])]
    entry = {'id': run, 'setup': setup_of(run, mode), 'agents': budget, 'n': len(subs), 'best': round(best, 4),
             'curve': curve, 'lock': round(sum(waits) / len(waits), 1) if waits else None,
             'hours': round(active(ts[-1]) / 60, 2), 'last': round(active(subs[-1]['t_submit']), 1), 'bad': sorted(bad), 'busy': sorted(busy)}
    if CODE:
        entry['code'] = CODE[ex['base']['harness_commit']]
    if run in DAG_RUNS:   # [parent submission indices (0 = the original), agent, speedup or None] per submission
        idx = {'n0000': 0}
        idx.update({n['id']: i for i, n in enumerate(subs, 1)})
        entry['dag'] = [[sorted(idx[q] for q in n['parents'] if q in idx), n['agent'],
                         round(n['speedup'], 4) if n.get('status') == 'scored' and n.get('speedup') is not None and n['id'] not in bad | busy else None]
                        for n in subs]
    seg = SEGS.get(run)
    if seg == 'manifest':
        tr = json.loads(show(f'results/{run}/run_manifest.json'))['transitions']
        seg = [(0 if k == 0 else active(iso(t['from'])), t['topology']) for k, t in enumerate(tr)]
    if seg == 'stages':
        tr = json.loads(show(f'results/{run}/run_manifest.json'))['stages']
        seg = [(0 if k == 0 else active(iso(t['started_at'])), t['topology']) for k, t in enumerate(tr)]
    if seg:
        out = []
        for at, topo in seg:
            if isinstance(at, str):   # a stage that begins with this node's submission
                k = next(i for i, n in enumerate(subs, 1) if n['id'] == at)
                at = active(subs[k - 1]['t_submit'])
            k = sum(1 for n in subs if active(n['t_submit']) < at) + 1
            out.append({'min': round(at, 1), 'x': k, 'topo': topo.replace('x', '×')})
        entry['segs'] = out
    return entry


if __name__ == '__main__':
    summary = json.loads(show('results/summary.json'))
    skipped = [r['run_id'] for r in summary if setup_of(r['run_id'], r['mode']) is None]
    if skipped:
        print('not on the page, skipped:', ' '.join(skipped))
    listed = {r['run_id'] for r in summary}
    runs = [run_entry(r['run_id'], r['mode'], r['budget_agents']) for r in summary if r['run_id'] not in skipped] + \
           [run_entry(*x) for x in EXTRA if x[0] not in listed and show(f'results/{x[0]}/export.json')]
    reps = {}
    for e in runs:
        reps[e['setup']] = reps.get(e['setup'], 0) + 1
        e['rep'] = reps[e['setup']]
    for e in runs:
        print(f"{e['id']:28s} {e['setup']:12s} r{e['rep']} n={e['n']:3d} best={e['best']:.3f} lock={e['lock']} "
              f"hours={e['hours']} bad={e['bad']} busy={len(e['busy'])} segs={[(s['topo'], s['min'], s['x']) for s in e.get('segs', [])]}")
    done = {e['id'] for e in runs}
    pending = [{'id': r, 'setup': setup_of(r, None), 'agents': 1 if 'single' in r else 8, 'state': st}
               for r, st in PENDING if r not in done]
    dst = SITE / 'assets' / 'data' / 'adaptive-swarm.js'
    # the published header names no repository, script path or branch (they stay private)
    dst.write_text('/* generated from the study\'s run records by the post\'s data export; do not edit by hand */\nwindow.ADAPTIVE_SWARM = ' + json.dumps({'runs': runs, 'pending': pending}, separators=(',', ':')) + ';\n')
    print('wrote', dst, dst.stat().st_size, 'bytes')
