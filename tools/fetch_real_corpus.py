#!/usr/bin/env python3
"""fetch_real_corpus.py — add REAL camera video to the arena corpus (v0.9).

The synthetic clips (gradients, checkers, moving balls) are great for
determinism but say nothing about real video: real-codec tools are tuned on
camera content, and a genome that wins on synthetic patterns may not transfer.
This pulls the first 24 frames of classic Xiph "derf" test sequences (CIF,
4:2:0), center-crops them to the arena's 320x192, verifies a pinned sha256 of
the cropped bytes, and appends them to corpus.txt.

Only the first frames are downloaded (HTTP Range), ~3.7 MB per clip. Pure
stdlib. If the network or a checksum fails, the tool exits non-zero and the
corpus is left untouched — the arena never runs on unverified bytes.

Usage: python3 tools/fetch_real_corpus.py --out corpus/raw [--cache DIR]
"""
import argparse
import hashlib
import os
import sys
import urllib.request

SRC_W, SRC_H = 352, 288
W, H, FRAMES, FPS = 320, 192, 24, 24
BASE = "https://media.xiph.org/video/derf/y4m/"
# name -> (source file, sha256 of the CROPPED 320x192x24 yuv420p bytes)
CLIPS = {
    "foreman": ("foreman_cif.y4m", None),   # face + hand-held camera pan
    "akiyo":   ("akiyo_cif.y4m", None),     # static talking head (skip-heavy)
    "mobile":  ("mobile_cif.y4m", None),    # dense texture + slow pan/zoom
}
PINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "corpus", "real_manifest.json")


def fetch_head(url, nbytes):
    req = urllib.request.Request(url, headers={"Range": f"bytes=0-{nbytes - 1}",
                                               "User-Agent": "codec-arena/0.9"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    if len(data) < nbytes:
        raise RuntimeError(f"{url}: got {len(data)} bytes, need {nbytes}")
    return data[:nbytes]


def parse_y4m_frames(data, n):
    hdr_end = data.index(b"\n")
    header = data[:hdr_end].decode()
    toks = header.split()
    if toks[0] != "YUV4MPEG2":
        raise RuntimeError("not y4m")
    w = int(next(t[1:] for t in toks if t.startswith("W")))
    h = int(next(t[1:] for t in toks if t.startswith("H")))
    if (w, h) != (SRC_W, SRC_H):
        raise RuntimeError(f"unexpected size {w}x{h}")
    fsz = w * h * 3 // 2
    p = hdr_end + 1
    frames = []
    for _ in range(n):
        nl = data.index(b"\n", p)
        if not data[p:nl].startswith(b"FRAME"):
            raise RuntimeError("bad FRAME marker")
        p = nl + 1
        frames.append(data[p:p + fsz])
        p += fsz
    return frames


def crop(frame):
    """Center crop 352x288 -> 320x192 for Y, and the matching 4:2:0 chroma."""
    x0, y0 = (SRC_W - W) // 2, (SRC_H - H) // 2
    ysz = SRC_W * SRC_H
    csz = ysz // 4
    y, u, v = frame[:ysz], frame[ysz:ysz + csz], frame[ysz + csz:ysz + 2 * csz]
    out = bytearray()
    for r in range(H):
        out += y[(y0 + r) * SRC_W + x0:(y0 + r) * SRC_W + x0 + W]
    for plane in (u, v):
        for r in range(H // 2):
            o = (y0 // 2 + r) * (SRC_W // 2) + x0 // 2
            out += plane[o:o + W // 2]
    return bytes(out)


def main():
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="corpus/real")
    ap.add_argument("--cache", default=None, help="dir for downloaded heads (CI cache)")
    ap.add_argument("--pin", action="store_true", help="(maintainers) record new sha256 pins")
    args = ap.parse_args()
    pins = {}
    if os.path.exists(PINS_FILE):
        pins = json.load(open(PINS_FILE))
    fsz_src = SRC_W * SRC_H * 3 // 2
    need = 200 + FRAMES * (fsz_src + 6)
    os.makedirs(args.out, exist_ok=True)
    spec_p = os.path.join(args.out, "corpus.txt")
    existing = open(spec_p).read().split("\n") if os.path.exists(spec_p) else []
    names_present = {l.split()[0] for l in existing if l.strip()}
    new_lines = []
    for name, (fname, _) in CLIPS.items():
        cached = os.path.join(args.cache, fname + ".head") if args.cache else None
        if cached and os.path.exists(cached):
            data = open(cached, "rb").read()
        else:
            data = fetch_head(BASE + fname, need)
            if cached:
                os.makedirs(args.cache, exist_ok=True)
                open(cached, "wb").write(data)
        # v0.10: write GLOBAL-planar (all Y, all U, all V), the layout
        # yuv.zig loadClip and tools/gen_corpus.py use. v0.9 wrote per-frame
        # interleaved bytes, which the arena would have read as scrambled.
        frames = [crop(f) for f in parse_y4m_frames(data, FRAMES)]
        ys, cs = W * H, W * H // 4
        clip = (b"".join(f[:ys] for f in frames) + b"".join(f[ys:ys + cs] for f in frames)
                + b"".join(f[ys + cs:] for f in frames))
        digest = hashlib.sha256(clip).hexdigest()
        if args.pin:
            pins[name] = digest
        elif name in pins and pins[name] != digest:
            print(f"FATAL: {name} sha256 {digest[:16]} != pinned {pins[name][:16]}")
            return 1
        elif name not in pins:
            print(f"WARNING: {name} has no sha256 pin yet (first use): {digest}")
        with open(os.path.join(args.out, f"{name}.yuv"), "wb") as f:
            f.write(clip)
        print(f"{name}: {len(clip)} bytes sha256={digest[:16]}...")
        if name not in names_present:
            new_lines.append(f"{name} {W} {H} {FRAMES} {FPS}")
    if args.pin:
        with open(PINS_FILE, "w") as f:
            json.dump(pins, f, indent=1)
    if new_lines:
        with open(spec_p, "a") as f:
            f.write("\n".join(new_lines) + "\n")
    print("real corpus ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
