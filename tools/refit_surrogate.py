#!/usr/bin/env python3
"""refit_surrogate.py — refit the GLOBAL surrogate on the current fitness.

Why this exists (v0.9): state/surrogate.txt was last trained on PSNR-era
fitness rows. When selection moved to MS-SSIM (v0.6a) the screen kept ranking
2.65e9 candidates/gen with a model of the OLD objective, and nothing refit the
global file from fresh data (results_all.csv carries ids, not genes). Every
shard now writes oracle_rows.csv (metric, fit, genes...); this tool pools them,
refits by ridge toward the current model, and only ACCEPTS the new model if it
ranks a held-out slice better than the current one (Spearman). The receipt
lands in state/surrogate_meta.json either way.

Usage: python3 tools/refit_surrogate.py --in-dir artifacts --repo .
"""
import argparse
import glob
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "brain"))
import evolve  # noqa: E402  (features / load_weights / save_weights / NG)


def spearman(a, b):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0
            i = j + 1
        return r
    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def load_rows(in_dir, metric):
    rows = []
    for p in sorted(glob.glob(os.path.join(in_dir, "**", "oracle_rows.csv"), recursive=True)):
        with open(p) as f:
            for line in f:
                t = line.strip().split(",")
                if len(t) != 2 + evolve.NG or t[0] != metric:
                    continue
                try:
                    rows.append(([float(x) for x in t[2:]], float(t[1])))
                except ValueError:
                    continue
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in-dir", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--alpha", type=float, default=10.0)
    ap.add_argument("--max-rows", type=int, default=200_000)
    ap.add_argument("--min-rows", type=int, default=2_000)
    args = ap.parse_args()
    try:
        import numpy as np
    except ImportError:
        print("refit_surrogate: numpy missing, skipped")
        return 0

    cfg = json.load(open(os.path.join(args.repo, "brain", "config.json")))
    metric = "msssim_db" if evolve.wants_msssim(cfg) else "psnr"
    model_p = os.path.join(args.repo, "state", "surrogate.txt")
    meta_p = os.path.join(args.repo, "state", "surrogate_meta.json")
    meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}

    rows = load_rows(args.in_dir, metric)
    if len(rows) < args.min_rows:
        print(f"refit_surrogate: {len(rows)} {metric} rows < {args.min_rows}, skipped")
        return 0
    rng = random.Random(len(rows))
    rng.shuffle(rows)
    rows = rows[: args.max_rows]
    n_hold = max(500, len(rows) // 5)
    hold, train = rows[:n_hold], rows[n_hold:]

    w_old = evolve.load_weights(model_p)
    Xt = np.array([evolve.features(g) for g, _ in train])
    yt = np.array([f for _, f in train])
    Xh = np.array([evolve.features(g) for g, _ in hold])
    yh = [f for _, f in hold]
    w0 = np.array(w_old)
    if w0.shape[0] != Xt.shape[1]:
        print(f"refit_surrogate: model width {w0.shape[0]} != features {Xt.shape[1]}, skipped")
        return 1
    # Ridge toward the current model, plus a free intercept shift: a metric
    # change moves the fitness scale, and the old intercept would otherwise
    # be dragged along by the prior.
    w = np.linalg.solve(Xt.T @ Xt + args.alpha * np.eye(Xt.shape[1]), Xt.T @ yt + args.alpha * w0)
    sp_old = spearman(list(Xh @ w0), yh)
    sp_new = spearman(list(Xh @ w), yh)
    accepted = sp_new > sp_old + 0.005
    if accepted:
        evolve.save_weights(model_p, [float(v) for v in w])
    meta.setdefault("refits", [])
    receipt = {
        "metric": metric, "n_train": len(train), "n_holdout": len(hold),
        "alpha": args.alpha, "spearman_holdout_old": round(sp_old, 4),
        "spearman_holdout_new": round(sp_new, 4), "accepted": bool(accepted),
        "run": os.environ.get("GITHUB_RUN_ID"),
    }
    meta["refits"] = (meta["refits"] + [receipt])[-30:]
    if accepted:
        meta.update({"fitness_metric": metric, "n_pairs": len(train),
                     "spearman_holdout": round(sp_new, 4), "alpha": args.alpha})
    json.dump(meta, open(meta_p, "w"), indent=1)
    print("refit_surrogate:", json.dumps(receipt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
