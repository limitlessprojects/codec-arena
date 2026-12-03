#!/usr/bin/env python3
"""anchor.py — benchmark the arena against REAL codecs via ffmpeg.

For every corpus clip, encode with x264 / x265 / libsvtav1 / libaom-av1 at
several rate points, decode back to raw, and measure PSNR with the SAME
instrument the arena uses (zig `arena psnr`) so numbers are comparable.

Writes benchmarks/baseline.json:
  { target_psnr: <x264 reference quality point>,
    codecs: { x264: [{qp, psnr, bpp}...], ... } }

Only codecs ffmpeg actually supports are measured; missing ones are recorded
as unavailable. Run from repo root.
"""
import argparse
import json
import os
import shutil
import subprocess
import math
import sys
import tempfile

CLIP_SETTINGS = [
    # (codec label, ffmpeg -c:v, rate-control args)
    # v0.9: the low-rate end is extended (x264 qp44/48/51, x265 qp46/50,
    # AV1 crf 58/63) so the anchor curves OVERLAP the bots' quality range.
    # Without overlap bdrate.bd_rate() returns None and the leaderboard's
    # BD-rate section silently never rendered.
    ("x264", "libx264", [["-qp", q] for q in ("24", "32", "40", "44", "48", "51")]),
    ("x265", "libx265", [["-qp", q] for q in ("28", "35", "42", "46", "50")]),
    ("svtav1", "libsvtav1", [["-crf", q] for q in ("32", "42", "52", "58", "63")]),
    ("libaom", "libaom-av1", [["-crf", q] for q in ("32", "42", "52", "58", "63")]),
]

# v0.9: raw elementary streams, not .mkv — the container's overhead used to
# be billed to the real codecs (~1-3% of the bits on these tiny clips),
# which flattered the bots. The bots' bpp counts bitstream bytes only.
RAW_FORMAT = {"libx264": ("h264", "264"), "libx265": ("hevc", "hevc"),
              "libsvtav1": ("obu", "obu"), "libaom-av1": ("obu", "obu")}


def read_corpus(path):
    clips = []
    with open(path) as f:
        for line in f:
            t = line.split()
            if len(t) == 5:
                clips.append((t[0], int(t[1]), int(t[2]), int(t[3]), int(t[4])))
    return clips


def ffmpeg_args(codec, rc):
    extra = []
    if codec == "libx264":
        extra = ["-preset", "medium"]
    elif codec == "libx265":
        # info=0 drops the encoder-settings SEI string (pure overhead)
        extra = ["-preset", "medium", "-x265-params", "info=0:log-level=error"]
    elif codec == "libsvtav1":
        extra = ["-preset", "8"]
    elif codec == "libaom-av1":
        extra = ["-cpu-used", "6", "-row-mt", "1"]
    return ["-c:v", codec] + rc + extra


def psnr_via_arena(zig, a, b, w, h, frames):
    """Returns (psnr_y, psnr_u, psnr_v, msssim_y). v0.9 binaries print MS-SSIM
    (same instrument + per-frame mean as the bots' oracle) as a 4th value;
    older binaries print fewer values — handled gracefully."""
    r = subprocess.run([zig, "psnr", a, b, str(w), str(h), str(frames)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    toks = r.stdout.split()
    y = float(toks[0])
    u = float(toks[1]) if len(toks) > 1 else None
    v = float(toks[2]) if len(toks) > 2 else None
    ms = float(toks[3]) if len(toks) > 3 else None
    return y, u, v, ms


def planar_to_interleaved(src, dst, w, h, frames):
    ys, cs = w * h, w * h // 4
    d = open(src, "rb").read()
    Y, U, V = d[:frames * ys], d[frames * ys:frames * (ys + cs)], d[frames * (ys + cs):frames * (ys + 2 * cs)]
    with open(dst, "wb") as f:
        for i in range(frames):
            f.write(Y[i * ys:(i + 1) * ys])
            f.write(U[i * cs:(i + 1) * cs])
            f.write(V[i * cs:(i + 1) * cs])


def interleaved_to_planar(src, dst, w, h, frames):
    ys, cs = w * h, w * h // 4
    fs = ys + 2 * cs
    d = open(src, "rb").read()
    if len(d) < frames * fs:
        raise RuntimeError(f"decoded {len(d)} bytes < {frames * fs}")
    with open(dst, "wb") as f:
        for i in range(frames):
            f.write(d[i * fs:i * fs + ys])
        for i in range(frames):
            f.write(d[i * fs + ys:i * fs + ys + cs])
        for i in range(frames):
            f.write(d[i * fs + ys + cs:(i + 1) * fs])


def msssim_db(m):
    """Same dB mapping as brain/evolve.py msssim_db / src/main.zig eval."""
    m = min(max(m, 1e-6), 1.0 - 1e-9)
    return -10.0 * math.log10(1.0 - m)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default="corpus/raw")
    ap.add_argument("--out", default="benchmarks/baseline.json")
    ap.add_argument("--zig", default="zig-out/bin/arena")
    args = ap.parse_args()

    clips = read_corpus(os.path.join(args.corpus, "corpus.txt"))
    results = {"target_psnr": None, "target_bpp": None,
               "protocol": "v0.9: raw elementary streams, Y-PSNR + MS-SSIM via arena psnr",
               "codecs": {}}

    for label, codec, rate_points in CLIP_SETTINGS:
        if shutil.which("ffmpeg") is None:
            continue
        # availability probe
        probe = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                               capture_output=True, text=True)
        if codec not in probe.stdout:
            results["codecs"][label] = "unavailable"
            continue
        points = []
        for rc in rate_points:
            tot_bits = 0
            tot_px = 0
            acc_psnr = 0.0
            acc_u = 0.0
            acc_v = 0.0
            n_planes = 0
            acc_ms = 0.0
            acc_ms_db = 0.0
            n_ms = 0
            ok = True
            for name, w, h, frames, fps in clips:
                src = os.path.join(args.corpus, f"{name}.yuv")
                with tempfile.TemporaryDirectory() as td:
                    fmt, ext = RAW_FORMAT[codec]
                    enc = os.path.join(td, f"out.{ext}")
                    dec = os.path.join(td, "dec.yuv")
                    # v0.10: corpus files are GLOBAL-planar (all Y, all U, all
                    # V — yuv.zig loadClip); ffmpeg rawvideo is per-frame
                    # interleaved. Feeding the file as-is made every real
                    # codec encode scrambled frames (from frame 1 on, "Y" was
                    # chroma mixed with other frames' luma).
                    src_il = os.path.join(td, "src_il.yuv")
                    planar_to_interleaved(src, src_il, w, h, frames)
                    r = subprocess.run(
                        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                         "-f", "rawvideo", "-pix_fmt", "yuv420p",
                         "-s", f"{w}x{h}", "-r", str(fps), "-i", src_il]
                        + ffmpeg_args(codec, rc) + ["-f", fmt, enc],
                        capture_output=True)
                    if r.returncode != 0:
                        ok = False
                        break
                    tot_bits += os.path.getsize(enc) * 8
                    r2 = subprocess.run(
                        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                         "-f", fmt, "-i", enc, "-f", "rawvideo", "-pix_fmt", "yuv420p", dec],
                        capture_output=True)
                    if r2.returncode != 0:
                        ok = False
                        break
                    dec_pl = os.path.join(td, "dec_planar.yuv")
                    interleaved_to_planar(dec, dec_pl, w, h, frames)
                    y, u, v, ms = psnr_via_arena(args.zig, src, dec_pl, w, h, frames)
                    acc_psnr += y
                    if ms is not None:
                        # per-clip dB THEN mean — the oracle's aggregation
                        acc_ms += ms
                        acc_ms_db += msssim_db(ms)
                        n_ms += 1
                    if u is not None:
                        acc_u += u
                        acc_v += v
                        n_planes += 1
                    tot_px += frames * w * h * 3 // 2
            if ok and tot_px:
                pt = {
                    "rc": " ".join(rc),
                    "psnr": round(acc_psnr / len(clips), 2),
                    "bpp": round(tot_bits / tot_px, 4),
                }
                if n_ms == len(clips):
                    pt["msssim"] = round(acc_ms / n_ms, 5)
                    pt["msssim_db"] = round(acc_ms_db / n_ms, 4)
                if n_planes:
                    pt["psnr_u"] = round(acc_u / n_planes, 2)
                    pt["psnr_v"] = round(acc_v / n_planes, 2)
                points.append(pt)
        results["codecs"][label] = points
        print(label, points)

    # target quality = the x264 point closest to 34 dB (arena's standard bar)
    x264 = [p for p in results["codecs"].get("x264", []) if isinstance(p, dict)]
    if x264:
        tgt = min(x264, key=lambda p: abs(p["psnr"] - 34.0))
        results["target_psnr"] = tgt["psnr"]
        results["target_bpp"] = tgt["bpp"]

    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(results, f, indent=1)
    print("target_psnr:", results["target_psnr"])


if __name__ == "__main__":
    main()
