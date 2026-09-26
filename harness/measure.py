"""Runs inside the sandbox, in the same process as the code under test. It only produces token
ids and handshake bytes; every number that matters (wall time, CPU time, hashes, comparisons)
is taken by the parent, so nothing printed or written here is trusted beyond the raw ids.

  measure.py time --pkg P --file F --out DIR --ctl FD
      construct, read F, write b"S", encode_batch([F], parallel=True), write b"E",
      write the flat uint32 ids to DIR/ids.bin, write b"W", then wait to be killed.
  measure.py ids --pkg P --docs D1 [D2 ...] --out DIR --ctl FD
      for each doc file: DIR/<i>.bin = flat ids of encode_batch([doc]); DIR/<i>.len = row lengths.
      Plus the edge set: each text via encode() (edge_single) and all via encode_batch (edge_batch).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

HARNESS = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["time", "ids"])
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--file")
    ap.add_argument("--docs", nargs="*", default=[])
    ap.add_argument("--batch", nargs="*", default=[], help="files encoded together as one multi-document batch")
    ap.add_argument("--edge", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ctl", type=int, required=True)
    a = ap.parse_args()

    sys.path.insert(0, a.pkg)
    import numpy as np
    import awkward as ak
    import gigatoken

    def flat(enc) -> "np.ndarray":
        return np.ascontiguousarray(ak.to_numpy(ak.flatten(enc)).astype(np.uint32, copy=False))

    def lens(enc) -> "np.ndarray":
        return np.ascontiguousarray(ak.to_numpy(ak.num(enc)).astype(np.int64, copy=False))

    tok = gigatoken.Tokenizer(a.tokenizer)
    if a.mode == "time":
        with open(a.file, "rb") as f:
            data = f.read()
        os.write(a.ctl, b"S")
        enc = tok.encode_batch([data], parallel=True)
        os.write(a.ctl, b"E")
        flat(enc).tofile(os.path.join(a.out, "ids.bin"))
        lens(enc).tofile(os.path.join(a.out, "ids.len"))
    else:
        for i, path in enumerate(a.docs):
            with open(path, "rb") as f:
                enc = tok.encode_batch([f.read()], parallel=True)
            flat(enc).tofile(os.path.join(a.out, f"doc{i}.bin"))
            lens(enc).tofile(os.path.join(a.out, f"doc{i}.len"))
        if a.batch:
            docs = []
            for path in a.batch:
                with open(path, "rb") as f:
                    docs.append(f.read())
            enc = tok.encode_batch(docs, parallel=True)
            flat(enc).tofile(os.path.join(a.out, "batch.bin"))
            lens(enc).tofile(os.path.join(a.out, "batch.len"))
        if a.edge:
            sys.path.insert(0, HARNESS)
            from edge import EDGE
            single = [np.asarray(tok.encode(t.encode("utf-8")), dtype=np.uint32) for t in EDGE]
            np.concatenate(single).tofile(os.path.join(a.out, "edge_single.bin"))
            np.asarray([len(s) for s in single], dtype=np.int64).tofile(os.path.join(a.out, "edge_single.len"))
            enc = tok.encode_batch([t.encode("utf-8") for t in EDGE], parallel=True)
            flat(enc).tofile(os.path.join(a.out, "edge_batch.bin"))
            lens(enc).tofile(os.path.join(a.out, "edge_batch.len"))
    os.write(a.ctl, b"W")
    time.sleep(3600)


if __name__ == "__main__":
    main()
