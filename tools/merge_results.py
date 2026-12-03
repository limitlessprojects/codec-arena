#!/usr/bin/env python3
"""merge_results.py — nightly arena merge: shards -> leaderboard, lessons,
hall of fame, lifetime counter, milestone report.

Inputs: a directory containing extracted artifacts:
  <in>/shard-XX/{results_all.csv,pop_final.txt,leaderboard.md,lessons.jsonl,
                  rd.json,champion.json,evals_count.txt,history.json}
  <in>/baseline.json   (optional; from anchor job)

Writes: LEADERBOARD.md, LESSONS.md (append), state/lifetime_evals.json,
halloffame/champion.json, benchmarks/baseline.json, and prints a milestone
report to stdout for the CI to turn into an issue.
"""
import argparse
import glob
import json
import math
import os
import sys


# Complexity-penalty exchange rates, read from brain/config.json so the merge
# layer and the evolution brain can never drift apart. Falls back to the
# v0.5b-era constants if the file is unreadable.
def load_cfg(repo):
    # Defaults mirror the deployed v0.6a rates (brain/config.json): lambda=14
    # on the PSNR scale, msssim_lambda=3.5 on the dB scale, complexity
    # penalties rescaled for the dB era (mu_dec 0.013 / nu_enc 0.005). A repo
    # config.json overrides every rate, so the merge layer and the brain can
    # never drift; these fallbacks exist for config-less/legacy repos.
    defaults = {"lambda": 14.0, "msssim_lambda": 3.5, "q_metric": "msssim_db",
                "mu_dec": 0.013, "nu_enc": 0.005,
                "dec_free": 8.0, "enc_free_s": 1.0}
    p = os.path.join(repo, "brain", "config.json")
    try:
        with open(p) as f:
            raw = json.load(f)
        # metric (v0.6a canonical key) aliases into q_metric.
        if "metric" in raw:
            defaults["q_metric"] = raw["metric"]
        for k in defaults:
            if k in raw:
                defaults[k] = raw[k] if k == "q_metric" else float(raw[k])
    except Exception:
        pass
    return defaults


def msssim_db(m):
    """Mean per-clip MS-SSIM (in M units) -> dB scale, clamped so M=1 maps
    to exactly 60 dB — same clamp as brain/evolve.py:msssim_db."""
    return -10.0 * math.log10(max(1e-6, min(1.0 - 1e-6, 1.0 - m)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in-dir", required=True)
    ap.add_argument("--repo", default=".")
    args = ap.parse_args()

    repo = args.repo
    shard_dirs = sorted(glob.glob(os.path.join(args.in_dir, "shard-*")))
    champs = []
    n_evals = 0
    n_screens = 0
    lessons = []
    control_ids = set()

    for sd in shard_dirs:
        ec = os.path.join(sd, "evals_count.txt")
        if os.path.exists(ec):
            with open(ec) as f:
                n_evals += int(f.read().strip() or 0)
        sc = os.path.join(sd, "screens_count.txt")
        shard_screens = None
        if os.path.exists(sc):
            with open(sc) as f:
                shard_screens = int(f.read().strip() or 0)
                n_screens += shard_screens
        cj = os.path.join(sd, "champion.json")
        if os.path.exists(cj):
            with open(cj) as f:
                cjd = json.load(f)
                champs.append(cjd)
                # v0.9 ablation: a shard that screened nothing is a control
                if shard_screens == 0:
                    control_ids.add(id(cjd))
        lj = os.path.join(sd, "lessons.jsonl")
        if os.path.exists(lj):
            with open(lj) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        lessons.append(json.loads(line))

    # ---- baseline ----
    base = None
    bp = os.path.join(args.in_dir, "baseline.json")
    if os.path.exists(bp):
        with open(bp) as f:
            base = json.load(f)
        os.makedirs(os.path.join(repo, "benchmarks"), exist_ok=True)
        with open(os.path.join(repo, "benchmarks", "baseline.json"), "w") as f:
            json.dump(base, f, indent=1)

    # ---- lifetime counters ----
    # lifetime_evals: real oracle measurements (encode+decode on the corpus).
    # search_evals: every candidate genome scored by ANY instrument
    #               (surrogate screens + oracle). The search-scale counter —
    #               this is "how many bots have attacked the problem".
    state_p = os.path.join(repo, "state", "lifetime_evals.json")
    state = {"lifetime_evals": 0, "runs": 0, "milestones": {}}
    if os.path.exists(state_p):
        with open(state_p) as f:
            state = json.load(f)
    if "search_evals" not in state:
        state["search_evals"] = state["lifetime_evals"]
    state["lifetime_evals"] += n_evals
    state["search_evals"] += n_evals + n_screens
    state["runs"] += 1
    for m, key in [("1e5", 100_000), ("1e6", 1_000_000), ("1e7", 10_000_000),
                   ("1e8", 100_000_000), ("1e9", 1_000_000_000)]:
        state.setdefault("milestones", {})
        if state["lifetime_evals"] >= key and m not in state["milestones"]:
            state["milestones"][m] = f"run {state['runs']}"
    for m, key in [("1e6", 1_000_000), ("1e9", 1_000_000_000),
                   ("1e12", 1_000_000_000_000)]:
        state.setdefault("search_milestones", {})
        if state["search_evals"] >= key and m not in state["search_milestones"]:
            state["search_milestones"][m] = f"run {state['runs']}"
    os.makedirs(os.path.dirname(state_p), exist_ok=True)
    with open(state_p, "w") as f:
        json.dump(state, f, indent=1)

    # ---- champion (global) ----
    # The Hall of Fame keeps the best bot EVER SEEN, not the best of this run:
    # a regression must never dethrone the champion, and the champion-gated
    # issue report must only fire on genuine improvements.
    #
    # v0.5c fix (fitness alignment): the merge gate previously compared on the
    # raw exchange rate psnr - lambda*bpp ONLY, while the scoreboard (and the
    # shard-side evolution) uses the complexity-penalized fitness from
    # brain/evolve.py:fitness(). That mismatch let a strictly slower encoder
    # (enc_ms10 963 -> 1403 at identical psnr/bpp) "win" by +0.0014 and dethrone
    # a better champion. The gate now scores with the SAME formula the brain
    # evolves against — one fitness, everywhere.
    report = []
    hof_champ = None
    if champs:
        cfg = load_cfg(repo)

        def fits(c):
            # Same formula as brain/evolve.py:fitness() (v0.6a): quality on
            # the MS-SSIM dB scale minus the rate/complexity penalties.
            # Legacy entries without the msssim column fall back to PSNR +
            # lambda (their era's scale); entries without enc/dec metrics
            # fall back to the quality-only rate rather than inventing
            # complexity numbers they never had.
            m = c.get("metrics", {})
            # ONE FITNESS EVERYWHERE: prefer the oracle-computed fitness-grade
            # msssim_db (mean of per-clip dB); dB(mean(M)) != mean(dB(M)) —
            # recomputing from the mean-M column would reintroduce the v0.5c
            # gate/brain drift. The msssim->dB path is only for champions
            # stamped before the msssim_db column existed.
            ms_db = m.get("msssim_db")
            if ms_db is None and m.get("msssim") is not None:
                ms_db = msssim_db(m["msssim"])
            if cfg.get("q_metric") == "msssim_db" and ms_db is not None:
                q = ms_db
                lam = cfg["msssim_lambda"]
            else:
                q = m.get("psnr", 0)
                lam = cfg["lambda"]
            score = q - lam * m.get("bpp", 99)
            enc = m.get("enc_est_ms10", m.get("enc_ms10"))  # v0.10 deterministic first
            dec = m.get("dec_mops")
            if enc is not None:
                score -= cfg["nu_enc"] * max(0.0, enc / 10.0 - cfg["enc_free_s"])
            if dec is not None:
                score -= cfg["mu_dec"] * max(0.0, dec - cfg["dec_free"])
            return score

        cand = max(champs, key=fits)
        # auditability: stamp the merge-layer fitness (same penalized formula
        # as the brain) so the stored fit ALWAYS reconciles with the displayed
        # psnr/bpp/complexity. The raw shard-side fitness (measured at the
        # shard's own operating point) is kept as fit_shard for provenance.
        cand["fit_merge"] = round(fits(cand), 4)
        if "fit" in cand:
            cand["fit_shard"] = cand["fit"]
        hof_p = os.path.join(repo, "halloffame", "champion.json")
        prev = None
        if os.path.exists(hof_p):
            try:
                with open(hof_p) as f:
                    prev = json.load(f)
            except Exception:
                prev = None
        # v0.6a migration law: PSNR-era and MS-SSIM-era fitness live on
        # different scales. A cross-era comparison must never silently
        # dethrone (the numbers are incomparable); the incumbent is archived
        # to halloffame/champion_<era>.json and the new era re-baselines.
        def era(c):
            m = c.get("metrics", {})
            return "msssim" if (m.get("msssim_db") is not None or m.get("msssim") is not None) else "psnr"
        cross_era = prev is not None and era(cand) != era(prev)
        # v0.9 protocol law: if the oracle itself changed (same genome would
        # measure differently), the incumbent's stored numbers are not
        # comparable to anything measured now. Archive it under its protocol
        # and let this run's best re-baseline the seat.
        cur_proto = cfg.get("protocol", "legacy")
        cross_proto = (prev is not None and not cross_era
                       and prev.get("protocol", "legacy") != cur_proto
                       and cand.get("protocol", "legacy") == cur_proto)
        if cross_proto:
            arch = os.path.join(repo, "halloffame",
                                f"champion_{prev.get('protocol', 'legacy').replace('.', '')}.json")
            if not os.path.exists(arch):
                with open(arch, "w") as f:
                    json.dump(prev, f, indent=1)
            # the Pareto archive was measured under the old oracle too
            par = os.path.join(repo, "halloffame", "pareto.json")
            if os.path.exists(par):
                os.replace(par, os.path.join(repo, "halloffame",
                           f"pareto_{prev.get('protocol', 'legacy').replace('.', '')}.json"))
            report.append(f"protocol change {prev.get('protocol', 'legacy')} -> {cur_proto}: "
                          f"champion {prev['id']} archived to {os.path.basename(arch)}; "
                          f"seat re-baselined by this run's best")
        dethrone = prev is None or cross_proto or (not cross_era and fits(cand) > fits(prev))
        if cross_era:
            # v0.6a era migration law (deployed design): cross-era fitness
            # scales are incomparable, so the candidate CANNOT dethrone — the
            # incumbent keeps the seat and the mismatch is flagged loudly.
            # Migration is an explicit re-measurement event: the champion is
            # re-run under the new metric and re-stamped (fit_ver), after
            # which same-era gating resumes (see docs/ROADMAP_V06.md).
            report.append(f"WARNING: metric-era mismatch — standing champion {prev['id']} "
                          f"({era(prev)}-era) vs candidate {cand['id']} ({era(cand)}-era): "
                          f"fitness scales are incomparable, candidate cannot dethrone. "
                          f"Re-measure and re-stamp the champion (fit_ver) to migrate eras.")
        if dethrone:
            os.makedirs(os.path.dirname(hof_p), exist_ok=True)
            with open(hof_p, "w") as f:
                json.dump(cand, f, indent=1)
            hof_champ = cand
            m = cand["metrics"]
            ms_db = m.get("msssim_db")
            if ms_db is None and m.get("msssim") is not None:
                ms_db = msssim_db(m["msssim"])
            ms_s = f" msssim_db={ms_db:.4f}" if ms_db is not None else ""
            report.append(f"champion: bot {cand['id']} (gen {cand['gen']}, tribe {cand['tribe']}) "
                          f"psnr={m['psnr']:.2f} bpp={m['bpp']:.4f}{ms_s} fit={cand['fit_merge']:.4f}")
        else:
            hof_champ = prev
            # backfill the stamp on the standing champion (one-time)
            if "fit_merge" not in prev:
                prev["fit_merge"] = round(fits(prev), 4)
                if "fit" in prev:
                    prev["fit_shard"] = prev["fit"]
                with open(hof_p, "w") as f:
                    json.dump(prev, f, indent=1)
            m = prev["metrics"]
            ms = m.get("msssim")
            ms_s = f" msssim={ms:.4f}" if ms is not None else ""
            report.append(f"champion retained: bot {prev['id']} "
                          f"psnr={m['psnr']:.2f} bpp={m['bpp']:.4f}{ms_s} "
                          f"(this run's best, bot {cand['id']}, did not beat it)")

    # ---- Pareto front archive (v0.5d) ----
    # The scalar fitness crowns one bot; the archive honors every trade-off
    # specialist (faster-at-equal-quality, smaller-at-equal-quality). NSGA-II
    # spirit, merge-side only — no protocol change, no selection impact.
    pareto_section = []
    try:
        sys.path.insert(0, os.path.join(repo, "tools"))
        import pareto as _pareto
        front, n_in = _pareto.update_archive(repo, champs)
        pareto_section = _pareto.leaderboard_section(front)
        report.append(f"pareto front: {len(front)} non-dominated champions "
                      f"(archive +{n_in} this run)")
    except Exception as e:
        print(f"WARNING: pareto archive skipped: {e}")

    # ---- BD-rate vs anchors (v0.5d; v0.9: both metrics, honest overlap) ----
    # The standard codec comparison metric, computed from the champion's RD
    # sweep (rd.json) against the anchor codec curves (baseline.json), on
    # BOTH quality axes: PSNR (the anchor-era bar) and MS-SSIM dB (the axis
    # selection actually optimizes). An empty table means the curves do not
    # overlap — said out loud, never silently dropped.
    q_key = "msssim_db" if load_cfg(repo).get("q_metric") == "msssim_db" else "psnr"
    bd_section = []
    try:
        sys.path.insert(0, os.path.join(repo, "tools"))
        import bdrate as _bdrate
        # The standing champion's RD curve: from this run's shard if it was
        # crowned now (persisted to halloffame/champion_rd.json), else the
        # persisted copy. Before v0.9 a retained champion had no curve, so the
        # BD table silently vanished on every run without a new crowning.
        rd_p = os.path.join(args.in_dir, f"shard-{hof_champ['shard']}", "rd.json") if hof_champ else None
        hof_rd_p = os.path.join(repo, "halloffame", "champion_rd.json")
        if base and isinstance(base.get("codecs"), dict):
            rd = None
            if rd_p and os.path.exists(rd_p):
                with open(rd_p) as f:
                    rd = json.load(f)
                if rd.get("id") in (None, hof_champ.get("id")):
                    rd["id"] = hof_champ.get("id")
                    with open(hof_rd_p, "w") as f:
                        json.dump(rd, f, indent=1)
                else:
                    rd = None
            if rd is None and os.path.exists(hof_rd_p):
                with open(hof_rd_p) as f:
                    rd = json.load(f)
                if rd.get("id") != hof_champ.get("id"):
                    rd = None
            bd_section = ["", "## Champion vs real codecs at EQUAL quality", "",
                          "BD-rate = average extra bits the champion's RD curve needs vs the",
                          "codec's curve over their common quality range (positive = champion",
                          "spends more bits). Point gap = extra bits at the champion's own",
                          "operating point. Selection metric: **" + q_key + "**.", "",
                          "| codec | BD-rate (PSNR) | BD-rate (MS-SSIM dB) | point gap (" + q_key + ") |",
                          "|---|---|---|---|"]
            bd_p = dict(_bdrate.champion_vs_anchors(rd, base, "psnr")) if rd else {}
            bd_m = dict(_bdrate.champion_vs_anchors(rd, base, "msssim_db")) if rd else {}
            gaps = {c: (b, g) for c, b, g in
                    _bdrate.point_gaps(hof_champ["metrics"], base, q_key)} if hof_champ else {}
            fmt = lambda v: "n/a (no overlap)" if v is None else f"{v:+.1f}%"
            for cname in base["codecs"]:
                g = gaps.get(cname)
                if g and isinstance(g[1], str):
                    gtxt = (f"{g[1]}% ({cname}'s lowest-rate point already beats the champion's "
                            f"quality at {g[0]:.4f} bpp)")
                elif g:
                    gtxt = f"{g[1]:+.1f}% ({cname} needs {g[0]:.4f} bpp)"
                else:
                    gtxt = "n/a (outside curve)"
                bd_section.append(f"| {cname} | {fmt(bd_p.get(cname))} | {fmt(bd_m.get(cname))} | {gtxt} |")
            bd_section.append("")
            if bd_p or bd_m or gaps:
                report.append("champion vs anchors: " + ", ".join(
                    f"{c} BD {fmt(bd_m.get(c, bd_p.get(c)))}" for c in base["codecs"]))
    except Exception as e:
        print(f"WARNING: BD-rate skipped: {e}")

    # ---- v0.9 real-video report: this run's best bot vs the anchors on real
    # camera clips (Xiph derf, report-only corpus; never used for selection).
    real_section = []
    try:
        brp = os.path.join(args.in_dir, "baseline_real.json")
        if champs and os.path.exists(brp):
            best = max(champs, key=fits)
            rj = os.path.join(args.in_dir, f"shard-{best['shard']}", "real.json")
            if os.path.exists(rj):
                breal = json.load(open(brp))
                rreal = json.load(open(rj))
                with open(os.path.join(repo, "benchmarks", "baseline_real.json"), "w") as f:
                    json.dump(breal, f, indent=1)
                pt = rreal["point"]
                real_section = ["", "## Real video check (Xiph derf clips, report-only)", "",
                                f"This run's best bot {rreal['id']} on real camera video: "
                                f"{pt['psnr']:.2f} dB PSNR / {pt['msssim_db']:.2f} MS-SSIM dB "
                                f"@ {pt['bpp']:.4f} bpp. Never used for selection — it measures "
                                f"whether wins on the synthetic corpus transfer.", "",
                                "| codec | BD-rate (PSNR) | BD-rate (MS-SSIM dB) | point gap (" + q_key + ") |",
                                "|---|---|---|---|"]
                bp_ = dict(_bdrate.champion_vs_anchors(rreal, breal, "psnr"))
                bm_ = dict(_bdrate.champion_vs_anchors(rreal, breal, "msssim_db"))
                gp_ = {c: (b, g) for c, b, g in _bdrate.point_gaps(pt, breal, q_key)}
                fmt2 = lambda v: "n/a (no overlap)" if v is None else f"{v:+.1f}%"
                for cname in (breal.get("codecs") or {}):
                    g = gp_.get(cname)
                    gt = ("n/a" if not g else (f"{g[1]}% (lowest-rate point already better)"
                                               if isinstance(g[1], str) else f"{g[1]:+.1f}%"))
                    real_section.append(f"| {cname} | {fmt2(bp_.get(cname))} | {fmt2(bm_.get(cname))} | {gt} |")
                real_section.append("")
    except Exception as e:
        print(f"WARNING: real-video report skipped: {e}")

    # ---- v0.9 surrogate ablation: screened shards vs control shards ----
    # The workflow runs the last shards with --screens 0 (classic GA, same
    # oracle budget). If the 2.65e9-screens/gen funnel is worth its CI
    # minutes, screened champions must beat control champions. Accumulated
    # across runs in state/ablation.json so the verdict is not one-run noise.
    ablation_section = []
    try:
        ctrl = [fits(c) for c in champs if id(c) in control_ids]
        scr = [fits(c) for c in champs if id(c) not in control_ids]
        if ctrl and scr:
            ab_p = os.path.join(repo, "state", "ablation.json")
            ab = json.load(open(ab_p)) if os.path.exists(ab_p) else {"runs": []}
            ab["runs"].append({"screened_mean": round(sum(scr) / len(scr), 4),
                               "screened_best": round(max(scr), 4),
                               "control_mean": round(sum(ctrl) / len(ctrl), 4),
                               "control_best": round(max(ctrl), 4),
                               "n_screened": len(scr), "n_control": len(ctrl)})
            ab["runs"] = ab["runs"][-200:]
            with open(ab_p, "w") as f:
                json.dump(ab, f, indent=1)
            rs = ab["runs"]
            d = [r["screened_mean"] - r["control_mean"] for r in rs]
            wins = sum(1 for x in d if x > 0)
            ablation_section = ["", "## Surrogate ablation (screens on vs off, same oracle budget)", "",
                                f"Runs measured: {len(rs)}. Screened shards' mean champion fitness beat the "
                                f"controls in {wins}/{len(rs)} runs; mean difference "
                                f"{sum(d) / len(d):+.3f} fitness. This run: screened "
                                f"{rs[-1]['screened_mean']:.3f} (best {rs[-1]['screened_best']:.3f}) vs "
                                f"control {rs[-1]['control_mean']:.3f} (best {rs[-1]['control_best']:.3f}).", ""]
            report.append(f"ablation: screened {rs[-1]['screened_mean']:.3f} vs control "
                          f"{rs[-1]['control_mean']:.3f}")
    except Exception as e:
        print(f"WARNING: ablation skipped: {e}")

    # ---- LEADERBOARD.md ----
    # (fits() and cfg from the champion block above; one fitness everywhere.)
    lb = ["# Leaderboard", "",
          "Every bot that ever lived in the arena is measured against the same",
          "corpus, the same decoder, the same exchange rate. Champions graduate",
          "to the Hall of Fame; the rest feed the lessons ledger.", "",
          f"Oracle evaluations (real encode+decode): **{state['lifetime_evals']:,}**",
          f"Candidate evaluations, all instruments (screens + oracle): **{state['search_evals']:,}**",
          f"Merge runs: {state['runs']}.  Oracle milestones: {json.dumps(state.get('milestones', {}))}",
          f"Search milestones: {json.dumps(state.get('search_milestones', {}))}", "",
          "The two counters never borrow from each other: a surrogate screen is",
          "a candidate judged cheaply; only the oracle (real encode+decode) can",
          "put a bot on this board.", ""]
    if base and isinstance(base.get("codecs"), dict):
        lb += ["## The bar (real codecs, same corpus, same PSNR + MS-SSIM instrument)", "",
               "Point shown per codec: its rate point closest to the x264 target quality.",
               "Bits are raw elementary-stream bytes (no container), same as the bots.", "",
               "| codec | PSNR | MS-SSIM dB | bpp |", "|---|---|---|---|"]
        for cname, pts in base["codecs"].items():
            if isinstance(pts, list) and pts:
                p = min(pts, key=lambda q: abs(q["psnr"] - (base.get("target_psnr") or 34)))
                ms = p.get("msssim_db")
                lb.append(f"| {cname} | {p['psnr']} | {'n/a' if ms is None else ms} | {p['bpp']} |")
        lb.append("")
    if champs:
        lb += ["## Shard champions (this run)", "",
               "| shard | bot | gen | tribe | psnr | bpp | ms-ssim |", "|---|---|---|---|---|---|---|"]
        for c in sorted(champs, key=lambda c: -fits(c))[:20]:
            m = c["metrics"]
            ms = m.get("msssim") or 0.0
            lb.append(f"| {c['shard']} | {c['id']} | {c['gen']} | {c['tribe']} | "
                      f"{m['psnr']:.2f} | {m['bpp']:.4f} | {ms:.4f} |")
        lb.append("")
        if base and base.get("target_psnr") and hof_champ is not None:
            # v0.9: no hardcoded anchor numbers — both sides come from data.
            c = hof_champ
            m = c["metrics"]
            tb = base.get("target_bpp")
            if tb is None:
                x = [p for p in base["codecs"].get("x264", []) if isinstance(p, dict)]
                tb = next((p["bpp"] for p in x if p["psnr"] == base["target_psnr"]), None)
            line = (f"Champion: {m['psnr']:.2f} dB PSNR"
                    + (f" / {m['msssim_db']:.2f} MS-SSIM dB" if m.get("msssim_db") is not None else "")
                    + f" @ {m['bpp']:.4f} bpp. x264 target point: {base['target_psnr']} dB PSNR"
                    + (f" @ {tb} bpp" if tb is not None else "") + ".")
            lb.append(line + " Equal-quality gaps are in the table below.")
            lb.append("")
        if pareto_section:
            lb += pareto_section
        if bd_section:
            lb += bd_section
        if real_section:
            lb += real_section
        if ablation_section:
            lb += ablation_section
        lb += ["## Gene credit (which genes selection rewards)", "",
               "See [GENE_CREDIT.md](GENE_CREDIT.md) — mined from every recorded",
               "generation's selection signals plus the champion lineage drift."]
        lb.append("")
    with open(os.path.join(repo, "LEADERBOARD.md"), "w") as f:
        f.write("\n".join(lb))

    # ---- LESSONS.md append ----
    if lessons:
        with open(os.path.join(repo, "LESSONS.md"), "a") as f:
            f.write(f"\n## Merge run {state['runs']}\n\n")
            seen_gens = set()
            for l in lessons[-200:]:
                key = (l.get("gen"), l.get("shard"))
                if key in seen_gens:
                    continue
                seen_gens.add(key)
                sig = l.get("signals", {})
                if sig:
                    top = sorted(sig.items(), key=lambda kv: -abs(kv[1]))[:5]
                    sigs = ", ".join(f"{k} {'+' if v > 0 else ''}{v}" for k, v in top)
                    f.write(f"- gen {l.get('gen')} shard {l.get('shard')} "
                            f"(fit {l.get('best_fit')}): {sigs}\n")

    # ---- gene credit report (v0.5d) ----
    # Which genes does selection actually reward? Mined from LESSONS.md + the
    # champion lineage. Cheap, honest, and the direct answer to "what is the
    # evolution using?".
    try:
        import subprocess as _sp2
        r = _sp2.run([sys.executable, os.path.join(repo, "tools", "gene_credit.py"),
                      "--repo", repo, "--out", "GENE_CREDIT.md"],
                     capture_output=True, text=True)
        if r.returncode == 0:
            print(f"gene credit: {r.stdout.strip()}")
        else:
            print(f"WARNING: gene_credit failed rc={r.returncode}: {r.stderr.strip()[-200:]}")
    except Exception as e:
        print(f"WARNING: gene_credit skipped: {e}")

    # ---- champion warm-start reseeding (v0.5b ops) ----
    # Every run used to re-walk from the same static v3-era seed file; shards
    # whose deterministic RNG path landed in a bad basin (shard 2: 24.98 dB @
    # 0.4694 bpp vs the pack at 26.3-27.1) stayed stuck forever. Rebuild
    # pop/seed.txt from the standing champion (jittered lineage tribes) plus
    # the classic archetypes so every run INHERITS the champion's basin.
    try:
        import subprocess as _sp
        hof_p = os.path.join(repo, "halloffame", "champion.json")
        seed_p = os.path.join(repo, "pop", "seed.txt")
        if os.path.exists(hof_p):
            os.makedirs(os.path.dirname(seed_p), exist_ok=True)
            r = _sp.run([sys.executable, os.path.join(repo, "tools", "gen_seed.py"),
                         "--champion", hof_p, "--out", seed_p],
                        capture_output=True, text=True)
            if r.returncode == 0:
                print(f"seed rewarmed: {r.stdout.strip()}")
            else:
                print(f"WARNING: seed rewarm failed rc={r.returncode}: {r.stderr.strip()[-200:]}")
    except Exception as e:
        print(f"WARNING: seed rewarm skipped: {e}")

    for line in report:
        print(line)
    print(f"lifetime_evals={state['lifetime_evals']} search_evals={state['search_evals']} "
          f"screens_this_run={n_screens} runs={state['runs']} "
          f"milestones={json.dumps(state.get('milestones', {}))} "
          f"search_milestones={json.dumps(state.get('search_milestones', {}))}")


if __name__ == "__main__":
    main()
