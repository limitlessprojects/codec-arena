# Leaderboard

Every bot that ever lived in the arena is measured against the same
corpus, the same decoder, the same exchange rate. Champions graduate
to the Hall of Fame; the rest feed the lessons ledger.

Oracle evaluations (real encode+decode): **10,141,300**
Candidate evaluations, all instruments (screens + oracle): **95,039,610,141,300**
Merge runs: 68.  Oracle milestones: {"1e5": "run 2", "1e6": "run 7", "1e7": "run 68"}
Search milestones: {"1e6": "run 4", "1e9": "run 4", "1e12": "run 4"}

The two counters never borrow from each other: a surrogate screen is
a candidate judged cheaply; only the oracle (real encode+decode) can
put a bot on this board.

## The bar (real codecs, same corpus, same PSNR + MS-SSIM instrument)

Point shown per codec: its rate point closest to the x264 target quality.
Bits are raw elementary-stream bytes (no container), same as the bots.

| codec | PSNR | MS-SSIM dB | bpp |
|---|---|---|---|
| x264 | 32.73 | 16.7266 | 0.1805 |
| x265 | 31.67 | 15.733 | 0.1099 |
| svtav1 | 32.3 | 15.397 | 0.0593 |
| libaom | 31.55 | 15.0453 | 0.0661 |

## Shard champions (this run)

| shard | bot | gen | tribe | psnr | bpp | ms-ssim |
|---|---|---|---|---|---|---|
| 19 | 190006920 | 28 | 14 | 25.01 | 0.2226 | 0.8434 |
| 2 | 20007042 | 28 | 13 | 25.06 | 0.2167 | 0.8432 |
| 13 | 9501300017 | 28 | 12 | 25.02 | 0.2205 | 0.8431 |
| 3 | 9500300045 | 28 | 13 | 25.05 | 0.2186 | 0.8431 |
| 6 | 60007106 | 28 | 17 | 25.06 | 0.2232 | 0.8431 |
| 5 | 9500500008 | 28 | 13 | 24.72 | 0.2146 | 0.8330 |
| 16 | 9501600017 | 28 | 15 | 24.90 | 0.2212 | 0.8393 |
| 0 | 7003 | 28 | 13 | 24.92 | 0.2058 | 0.8418 |
| 10 | 9501000022 | 28 | 13 | 24.91 | 0.2197 | 0.8389 |
| 11 | 110006949 | 28 | 17 | 24.92 | 0.2180 | 0.8394 |
| 1 | 10007025 | 28 | 13 | 24.83 | 0.2178 | 0.8381 |
| 14 | 9501400038 | 28 | 13 | 24.81 | 0.2208 | 0.8384 |
| 12 | 9501200017 | 28 | 17 | 25.02 | 0.2176 | 0.8427 |
| 18 | 9501800036 | 28 | 14 | 24.83 | 0.2114 | 0.8342 |
| 17 | 9501700051 | 28 | 17 | 24.75 | 0.2194 | 0.8342 |
| 9 | 9500900035 | 28 | 15 | 24.87 | 0.2190 | 0.8392 |
| 8 | 80007145 | 28 | 13 | 24.84 | 0.2212 | 0.8384 |
| 4 | 9500400051 | 28 | 13 | 24.94 | 0.2220 | 0.8399 |
| 15 | 9501500043 | 28 | 15 | 24.99 | 0.2226 | 0.8418 |
| 7 | 9500700017 | 28 | 13 | 24.88 | 0.2217 | 0.8388 |

Champion: 32.29 dB PSNR / 16.53 MS-SSIM dB @ 0.1762 bpp. x264 target point: 32.73 dB PSNR @ 0.1805 bpp. Equal-quality gaps are in the table below.

## The Pareto front (non-dominated champions ever)

| bot | quality | metric | bpp | enc (ms10, est.) | dec_mops |
|---|---|---|---|---|---|
| 190006920 | 9.8997 | msssim_db | 0.2226 | 4053.5 | 38.88 |
| 20007042 | 9.8972 | msssim_db | 0.2167 | 4097.5 | 39.2 |
| 9501300017 | 9.8922 | msssim_db | 0.2205 | 4099.5 | 38.88 |
| 9500300045 | 9.8788 | msssim_db | 0.2186 | 4126.2 | 38.46 |
| 9501200017 | 9.8652 | msssim_db | 0.2176 | 5856.8 | 38.27 |
| 7003 | 9.8448 | msssim_db | 0.2058 | 5485.8 | 37.67 |
| 9501000022 | 9.7239 | msssim_db | 0.2197 | 5296.8 | 37.72 |
| 110006949 | 9.7204 | msssim_db | 0.2180 | 5389.7 | 38.85 |
| 9501600017 | 9.7132 | msssim_db | 0.2212 | 4949.9 | 38.28 |
| 10007025 | 9.6551 | msssim_db | 0.2178 | 5313.2 | 37.88 |
| 9501700051 | 9.5974 | msssim_db | 0.2194 | 6381.8 | 37.64 |
| 9501800036 | 9.5936 | msssim_db | 0.2114 | 6119.9 | 37.38 |
| 9500500008 | 9.5438 | msssim_db | 0.2146 | 4592.8 | 38.38 |

A bot on this line is unbeatable on at least one trade-off axis —
the crowning rule uses the scalar fitness, this board honors the
specialists (faster-at-equal-quality, smaller-at-equal-quality).

## Champion vs real codecs at EQUAL quality

BD-rate = average extra bits the champion's RD curve needs vs the
codec's curve over their common quality range (positive = champion
spends more bits). Point gap = extra bits at the champion's own
operating point. Selection metric: **msssim_db**.

| codec | BD-rate (PSNR) | BD-rate (MS-SSIM dB) | point gap (msssim_db) |
|---|---|---|---|
| x264 | -6.9% | -4.2% | +0.1% (x264 needs 0.1760 bpp) |
| x265 | +42.2% | +44.7% | +41.2% (x265 needs 0.1248 bpp) |
| svtav1 | +210.8% | +162.7% | +131.8% (svtav1 needs 0.0760 bpp) |
| libaom | +138.6% | +117.9% | +108.0% (libaom needs 0.0847 bpp) |


## Real video check (Xiph derf clips, report-only)

This run's best bot 190006920 on real camera video: 19.89 dB PSNR / 5.68 MS-SSIM dB @ 0.3375 bpp. Never used for selection — it measures whether wins on the synthetic corpus transfer.

| codec | BD-rate (PSNR) | BD-rate (MS-SSIM dB) | point gap (msssim_db) |
|---|---|---|---|
| x264 | n/a (no overlap) | n/a (no overlap) | >=2643.9% (lowest-rate point already better) |
| x265 | n/a (no overlap) | n/a (no overlap) | >=4937.3% (lowest-rate point already better) |
| svtav1 | n/a (no overlap) | n/a (no overlap) | >=2077.4% (lowest-rate point already better) |
| libaom | n/a (no overlap) | n/a (no overlap) | >=2516.3% (lowest-rate point already better) |


## Surrogate ablation (screens on vs off, same oracle budget)

Runs measured: 2. Screened shards' mean champion fitness beat the controls in 0/2 runs; mean difference -0.219 fitness. This run: screened 5.838 (best 6.689) vs control 6.057 (best 6.697).

## Gene credit (which genes selection rewards)

See [GENE_CREDIT.md](GENE_CREDIT.md) — mined from every recorded
generation's selection signals plus the champion lineage drift.
