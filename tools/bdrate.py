#!/usr/bin/env python3
"""bdrate.py — Bjontegaard delta-rate, the standard codec comparison metric.

Answers "how many % fewer bits does codec A need for the same quality as
codec B?" over a rate-distortion CURVE, not a single point. The arena keeps
RD curves per champion (rd.json: baseq-gene sweep) and per anchor codec
(benchmarks/baseline.json: qp sweeps) — this tool joins them.

Method: monotone piecewise-cubic (PCHIP) integration of log-rate vs PSNR,
the recommended variant over the original cubic-spline BD (which can
oscillate on sparse points). Pure stdlib — no scipy.

References: Bjontegaard 2001; the 2024 tutorial overview (arXiv:2401.04039);
FAU-LMS/bjontegaard python implementations.

Usage:  python3 tools/bdrate.py --rd shard-3/rd.json --baseline benchmarks/baseline.json
        (or import bd_rate(curve_a, curve_b) -> percent)
"""
import math


def _pchip_slopes(xs, ys):
    """Fritsch-Carlson monotone slopes for PCHIP."""
    n = len(xs)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    m[0] = d[0]
    m[-1] = d[-1]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] <= 0:
            m[i] = 0.0
        else:
            w1 = 2 * h[i] + h[i - 1]
            w2 = h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    return m, h


def _pchip_eval(xs, ys, x):
    m, h = _pchip_slopes(xs, ys)
    # locate interval
    lo, hi = 0, len(xs) - 1
    if x <= xs[0]:
        i = 0
    elif x >= xs[-1]:
        i = len(xs) - 2
    else:
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if xs[mid] <= x:
                lo = mid
            else:
                hi = mid
        i = lo
    t = (x - xs[i]) / h[i]
    t2, t3 = t * t, t * t * t
    h00 = 2 * t3 - 3 * t2 + 1
    h10 = t3 - 2 * t2 + t
    h01 = -2 * t3 + 3 * t2
    h11 = t3 - t2
    return h00 * ys[i] + h10 * h[i] * m[i] + h01 * ys[i + 1] + h11 * h[i] * m[i + 1]


def _integrate(xs, ys, lo, hi):
    """Trapezoid integral of the PCHIP curve over [lo, hi]. Points outside the
    data range use the end-segment Hermite (exact for locally-linear RD data,
    mild extrapolation otherwise — bounded by one point spacing)."""
    total = 0.0
    steps = 200
    prev = _pchip_eval(xs, ys, lo)
    for k in range(1, steps + 1):
        x = lo + (hi - lo) * k / steps
        cur = _pchip_eval(xs, ys, x)
        total += (prev + cur) * (hi - lo) / steps / 2
        prev = cur
    return total


def _clean(curve, key):
    """(quality, log bpp) pairs, sorted, deduplicated on quality, made
    monotone (an RD curve where more bits buy less quality is a sweep
    artifact; keep the cheapest point per quality level)."""
    pts = sorted((p[key], math.log(p["bpp"])) for p in curve
                 if p.get(key) is not None and p.get("bpp", 0) > 0)
    out = []
    for q, lb in pts:
        if out and q <= out[-1][0]:
            continue
        if out and lb <= out[-1][1]:
            # higher quality for fewer bits: earlier point is dominated
            out.pop()
        out.append((q, lb))
    return out


def bd_rate(ref, test, key="psnr"):
    """BD-rate in %: negative = test needs fewer bits than ref at equal quality.
    ref/test: lists of {key: float, "bpp": float}, >= 4 points recommended,
    >= 2 required. The quality axis (key: "psnr" or "msssim_db") is the
    integration variable (ranges must overlap; clipped to the common range)."""
    if len(ref) < 2 or len(test) < 2:
        return None
    r = _clean(ref, key)
    t = _clean(test, key)
    if len(r) < 2 or len(t) < 2:
        return None
    lo = max(r[0][0], t[0][0])
    hi = min(r[-1][0], t[-1][0])
    if hi <= lo:
        return None
    # v0.10: interpolate each curve through ALL its points and integrate over
    # the common range. The old code kept only points INSIDE the overlap and
    # gave up below 2 — with sparse anchor sweeps that dropped most pairs.
    rx = [p for p, _ in r]
    ry = [v for _, v in r]
    tx = [p for p, _ in t]
    ty = [v for _, v in t]
    int_r = _integrate(rx, ry, lo, hi)
    int_t = _integrate(tx, ty, lo, hi)
    avg_r = int_r / (hi - lo)
    avg_t = int_t / (hi - lo)
    return (math.exp(avg_t - avg_r) - 1.0) * 100.0


def bits_at_quality(curve, q, key="psnr"):
    """bpp a codec needs to reach quality q, by PCHIP interpolation of log-bpp
    over quality. None if q is outside the curve's measured range (no
    extrapolation: an honest gap or no number at all)."""
    c = _clean(curve, key)
    if len(c) < 2 or not (c[0][0] <= q <= c[-1][0]):
        return None
    xs = [a for a, _ in c]
    ys = [b for _, b in c]
    return math.exp(_pchip_eval(xs, ys, q))


def champion_vs_anchors(rd, baseline, key="psnr"):
    """Join a shard champion's rd.json with the anchor baseline.json on the
    quality axis `key`. Returns [(codec, bd_rate_pct), ...] sorted best-first."""
    curve = [p for p in rd.get("curve", []) if p.get(key) is not None]
    if len(curve) < 2:
        return []
    out = []
    for codec, pts in (baseline.get("codecs") or {}).items():
        if not isinstance(pts, list) or len(pts) < 2:
            continue
        bd = bd_rate(pts, curve, key)  # positive => champion needs MORE bits (worse)
        if bd is not None:
            out.append((codec, round(bd, 2)))
    return sorted(out, key=lambda kv: kv[1])


def point_gaps(point, baseline, key="psnr"):
    """Single-point honesty check: for the champion's operating point, the
    bpp each anchor codec needs for the SAME quality on the SAME metric.
    Returns [(codec, anchor_bpp, extra_bits_pct)], extra > 0 = champion
    spends more bits."""
    out = []
    q = point.get(key)
    if q is None or not point.get("bpp"):
        return out
    for codec, pts in (baseline.get("codecs") or {}).items():
        if not isinstance(pts, list):
            continue
        b = bits_at_quality(pts, q, key)
        if b:
            out.append((codec, round(b, 4), round((point["bpp"] / b - 1.0) * 100.0, 1)))
            continue
        # Below the codec's lowest-quality point: no interpolation, but if
        # that point is BETTER and CHEAPER than the champion, the champion is
        # dominated by at least that margin — report it as a lower bound.
        c = _clean(pts, key)
        if c and q < c[0][0] and point["bpp"] > math.exp(c[0][1]):
            lo = math.exp(c[0][1])
            out.append((codec, round(lo, 4), ">=" + str(round((point["bpp"] / lo - 1.0) * 100.0, 1))))
    return sorted(out, key=lambda t: float(str(t[2]).lstrip(">=")))


if __name__ == "__main__":
    import argparse, json
    ap = argparse.ArgumentParser()
    ap.add_argument("--rd", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--metric", default="psnr", choices=["psnr", "msssim_db"])
    args = ap.parse_args()
    with open(args.rd) as f:
        rd = json.load(f)
    with open(args.baseline) as f:
        base = json.load(f)
    print(f"champion shard {rd.get('shard')} vs anchors (BD-rate %, negative = fewer bits needed):")
    for codec, bd in champion_vs_anchors(rd, base, args.metric):
        print(f"  {codec:10s} {bd:+8.2f}%")
