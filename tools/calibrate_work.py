#!/usr/bin/env python3
"""calibrate_work.py — fit the deterministic encode-time model (v0.10).

Fitness used to charge encode WALL-CLOCK time (enc_ms10), which depends on
the runner's CPU and on whatever else is running: the same genome scored
differently on different shards. The oracle now emits exact event counts per
category (codec.Work: search/interp/intra pixels, 8x8 and 16x16 transforms,
half-plane and filter pixels, arithmetic-coder decisions, output bytes, frame
pixels). This tool measures many diverse genomes, fits non-negative weights
so that  sum(w_i * count_i) ~= enc_ms10  (least squares, NNLS by active-set
elimination), rescales to the reference machine, and writes the weights to
brain/config.json "work_model". From then on the complexity term is a pure
function of the genome and the corpus.

Run on an otherwise idle machine:
  python3 tools/calibrate_work.py --n 80 --ref-ms10 <enc_ms10 of the champion
        measured on a GitHub runner>   (rescales local timing to CI speed)
"""
import argparse
import json
import os
import random
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "brain"))
import evolve  # noqa: E402

FIELDS = ["search_px", "interp_px", "intra_px", "tx8", "tx16", "halfplane_px",
          "filter_px", "ac_bits", "bytes", "frame_px"]


def nnls(X, y, np):
    active = list(range(X.shape[1]))
    while True:
        w, *_ = np.linalg.lstsq(X[:, active], y, rcond=None)
        neg = [a for a, v in zip(active, w) if v < 0]
        if not neg:
            full = np.zeros(X.shape[1])
            full[active] = w
            return full
        active = [a for a in active if a not in neg]
        if not active:
            return np.zeros(X.shape[1])


def main():
    import numpy as np
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=80)
    ap.add_argument("--zig", default="zig-out/bin/arena")
    ap.add_argument("--corpus", default="corpus/raw")
    ap.add_argument("--config", default="brain/config.json")
    ap.add_argument("--champion", default="halloffame/champion.json")
    ap.add_argument("--ref-ms10", type=float, default=None,
                    help="champion enc_ms10 on the reference machine (CI runner)")
    ap.add_argument("--ref-factor", type=float, default=None,
                    help="reference-machine speed / this machine's (overrides --ref-ms10)")
    ap.add_argument("--rows-cache", default=None, help="reuse/save measured rows (json)")
    ap.add_argument("--repeats", type=int, default=2, help="min-of-N timing per genome")
    args = ap.parse_args()

    rng = random.Random(7)
    pop = evolve.load_pop("pop/seed.txt")
    champ = json.load(open(args.champion))
    cg = list(champ["g"])
    bots = [{"id": 1, "gen": 0, "pa": 0, "pb": 0, "tribe": 0, "g": cg}]
    while len(bots) < args.n:
        src = pop[rng.randrange(len(pop))]
        g = [min(1.0, max(0.0, x + rng.gauss(0, 0.25))) for x in src["g"]]
        if rng.random() < 0.3:  # make sure every structural tool appears
            for i in range(16, 23):
                g[i] = rng.random()
        bots.append({"id": len(bots) + 1, "gen": 0, "pa": 0, "pb": 0, "tribe": 0, "g": g})

    rows = {}
    if args.rows_cache and os.path.exists(args.rows_cache):
        rows = {int(k): v for k, v in json.load(open(args.rows_cache)).items()}
    for rep in range(0 if rows else args.repeats):
        res = run_counts(args, bots)
        for k, v in res.items():
            if k not in rows or v["enc_ms10"] < rows[k]["enc_ms10"]:
                rows[k] = v
    if args.rows_cache:
        json.dump(rows, open(args.rows_cache, "w"))
    ids = sorted(rows)
    X = np.array([[rows[i]["w"][f] for f in FIELDS] for i in ids], dtype=np.float64)
    y = np.array([rows[i]["enc_ms10"] for i in ids], dtype=np.float64)
    scale = X.max(axis=0)
    scale[scale == 0] = 1.0
    w = nnls(X / scale, y, np) / scale
    pred = X @ w
    r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    rel = np.abs(pred - y) / np.maximum(y, 1)
    factor = 1.0
    if args.ref_factor:
        factor = args.ref_factor
    elif args.ref_ms10 and 1 in rows:
        local_champ = float(X[ids.index(1)] @ w)
        factor = args.ref_ms10 / local_champ
    model = {"fields": FIELDS,
             "weights_ms10": [float(v * factor) for v in w],
             "fit_r2": round(float(r2), 4),
             "median_rel_err": round(float(np.median(rel)), 4),
             "n": len(ids), "ref_factor": round(factor, 4),
             "note": "enc_ms10 ~= sum(weights * counts) on the reference machine "
                     "(GitHub ubuntu-latest); counts from arena eval columns 11-20"}
    cfg_s = open(args.config).read()
    cfg = json.loads(cfg_s)
    cfg["work_model"] = model
    with open(args.config, "w") as f:
        json.dump(cfg, f, indent=1)
        f.write("\n")
    print(json.dumps({k: v for k, v in model.items() if k != "note"}, indent=1))


def run_counts(args, bots):
    out = "/tmp/calib.csv"
    with open(out + ".pop", "w") as f:
        for b in bots:
            f.write(evolve.genome_line(b) + "\n")
    r = subprocess.run([args.zig, "eval", "--corpus", args.corpus, "--pop", out + ".pop",
                        "--out", out], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    res = {}
    for line in open(out):
        t = line.strip().split(",")
        if len(t) < 20:
            continue
        res[int(t[0])] = {"enc_ms10": float(t[3]),
                          "w": {f: float(t[10 + i]) for i, f in enumerate(FIELDS)}}
    return res


if __name__ == "__main__":
    main()
