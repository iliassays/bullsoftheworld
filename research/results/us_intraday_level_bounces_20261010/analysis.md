# US intraday level-bounce event study

Data cutoff: **2026-10-09** · split: **2026-06-23** · symbols: **50** · bars: **989,040** · events: **35,797**.

This is a descriptive event study, not a trading strategy. Entry is the next five-minute open after an observed retest; same-bar target/stop ambiguity counts as a loss.

## Whole-panel result

| Window | Events | Ambiguous | Conservative win | Ordered-only win | Median 30m return | Median 30m MFE |
|---|---:|---:|---:|---:|---:|---:|
| Discovery | 25,177 | 8,158 (32.40%) | 33.77% | 50.03% | 0.01% | 0.39% |
| Holdout | 10,620 | 3,702 (34.86%) | 32.49% | 49.97% | 0.00% | 0.37% |

## Aggregate level behavior in holdout

| Level | Role | N | Win rate | 95% low | Median 30m return | Median MFE | Touch volume | FDR q |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| OR15H | resistance | 2,353 | 41.18% | 39.21% | 0.02% | 0.33% | 1.14x | 1.000 |
| OR15H | support | 108 | 47.22% | 38.06% | 0.12% | 0.29% | 1.18x | 1.000 |
| OR15L | resistance | 106 | 40.57% | 31.71% | 0.08% | 0.42% | 1.14x | 1.000 |
| OR15L | support | 2,414 | 40.64% | 38.70% | -0.01% | 0.33% | 1.11x | 1.000 |
| PDC | resistance | 1,047 | 25.69% | 23.14% | 0.02% | 0.45% | 0.93x | 1.000 |
| PDC | support | 1,247 | 20.93% | 18.76% | -0.04% | 0.41% | 0.95x | 1.000 |
| PDH | resistance | 1,095 | 26.30% | 23.78% | 0.02% | 0.37% | 1.14x | 1.000 |
| PDH | support | 548 | 23.72% | 20.35% | -0.07% | 0.38% | 1.07x | 1.000 |
| PDL | resistance | 461 | 27.77% | 23.87% | 0.05% | 0.47% | 1.05x | 1.000 |
| PDL | support | 1,205 | 26.47% | 24.06% | -0.00% | 0.40% | 1.13x | 1.000 |

## Holdout volume regimes with at least 100 resolved events

| Level | Role | Volume | Resolved | Win rate | Median 30m return | Median reaction volume |
|---|---|---|---:|---:|---:|---:|
| OR15H | resistance | low | 536 | 43.10% | 0.05% | 0.74x |
| OR15H | resistance | normal | 705 | 39.72% | 0.01% | 0.96x |
| OR15H | resistance | high | 1,112 | 41.19% | 0.00% | 1.44x |
| OR15L | support | low | 600 | 37.17% | -0.04% | 0.74x |
| OR15L | support | normal | 766 | 39.82% | -0.00% | 0.98x |
| OR15L | support | high | 1,048 | 43.23% | 0.00% | 1.40x |
| PDC | resistance | low | 365 | 25.75% | 0.06% | 0.70x |
| PDC | resistance | normal | 367 | 23.43% | 0.04% | 0.92x |
| PDC | resistance | high | 315 | 28.25% | -0.02% | 1.35x |
| PDC | support | low | 410 | 20.49% | -0.03% | 0.71x |
| PDC | support | normal | 441 | 21.77% | -0.04% | 0.98x |
| PDC | support | high | 396 | 20.45% | -0.03% | 1.35x |
| PDH | resistance | low | 248 | 19.35% | 0.06% | 0.76x |
| PDH | resistance | normal | 339 | 24.19% | 0.00% | 0.94x |
| PDH | resistance | high | 508 | 31.10% | 0.00% | 1.57x |
| PDH | support | low | 138 | 22.46% | -0.07% | 0.74x |
| PDH | support | normal | 190 | 23.68% | -0.03% | 0.93x |
| PDH | support | high | 220 | 24.55% | -0.11% | 1.50x |
| PDL | resistance | low | 127 | 28.35% | 0.02% | 0.68x |
| PDL | resistance | normal | 172 | 25.58% | 0.09% | 0.99x |
| PDL | resistance | high | 162 | 29.63% | -0.00% | 1.34x |
| PDL | support | low | 284 | 25.70% | -0.02% | 0.73x |
| PDL | support | normal | 378 | 22.49% | -0.03% | 1.00x |
| PDL | support | high | 543 | 29.65% | 0.03% | 1.43x |

## Ticker-level descriptive candidates

Consistent discovery/holdout candidates before FDR: **0**. Candidates surviving 10% FDR: **0**.

| Ticker | Best level | Role | Discovery win | Holdout N | Holdout win | Median 30m return | FDR q |
|---|---|---|---:|---:|---:|---:|---:|

## Interpretation boundary

No ticker-level pattern passed the preregistered false-discovery gate. The tables may prioritize future research and live shadow observation, but they are not validated trade signals. The selected universe is survivorship-biased, the sample covers one year, and spread, slippage, option execution and regime breadth remain untested.

