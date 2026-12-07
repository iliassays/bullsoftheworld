# US intraday level-bounce result

Recorded: 10 October 2026

Experiment: `us_intraday_level_bounces_v1`

## Decision

Reject the generic claim that PDH, PDL, PDC or the 15-minute opening range creates a standalone,
repeatable 30-minute bounce edge across the current 50-symbol universe.

Do not publish ticker-specific bounce signals from this result. No ticker-level pattern passed the
fixed discovery/holdout consistency, minimum-sample, positive-return and 10% false-discovery gates.

Retain two opening-range role-reversal structures as forward research questions only:

1. price breaks above OR15H and later makes its first support retest;
2. price breaks below OR15L and later makes its first resistance retest.

Their directional returns were positive in both chronological windows, but their samples were
small and their target/stop outcomes did not pass the registered statistical gate. They require new
forward sessions and finer intrabar data; the inspected holdout cannot be reused as unseen proof.

## Data

- 50 currently selected liquid US underlyings;
- 989,040 provider-native five-minute RTH candles;
- 255 sessions from 6 October 2025 through 9 October 2026;
- 35,797 first-retest events;
- chronological split on 23 June 2026: 25,177 discovery events and 10,620 holdout events;
- canonical source: Bulls `intraday_bars`, with no extended-hours candles.

This is a selected surviving universe, not a historical point-in-time universe. Results therefore
cannot establish a broad US-equity population effect.

## Frozen event definition

- Levels: prior RTH high, low and close; OR15 high and low after the first three five-minute bars.
- Touch: first unambiguous session retest after the previous close was outside a causal zone.
- Zone half-width: greater of five basis points or 0.15 times the causal 20-bar ATR.
- Observable entry reference: the next five-minute bar's open after the completed touch bar.
- Win: 0.5 ATR favorable barrier before a symmetric stop within six bars.
- Same-bar target and stop: conservative loss because five-minute bars cannot reveal ordering.
- Excursion: directional MFE, MAE and close return over 30 and 60 minutes.
- Volume: touch and reaction volume relative to the same clock slot over prior sessions.

The specification hash is
`f6f44e98da651baae0a66d27dee58eda40c3f80767f20054d3db7052c91f78e3`.

## Main result

| Window | Events | Intrabar ambiguous | Conservative win rate | Ordered-only win rate | Median 30m return | Median 30m MFE |
|---|---:|---:|---:|---:|---:|---:|
| Discovery | 25,177 | 32.40% | 33.77% | 50.03% | +0.01% | 0.39% |
| Holdout | 10,620 | 34.86% | 32.49% | 49.97% | 0.00% | 0.37% |

The conservative win rate is depressed by unresolved ordering inside five-minute candles. Excluding
those ambiguous candles for description only, the holdout is almost exactly 50/50. The result does
not support a generic bounce advantage.

## Holdout behavior by level

| Level and role | Resolved | Win rate | Median directional return | Median MFE | Median touch volume |
|---|---:|---:|---:|---:|---:|
| OR15H resistance from below | 2,353 | 41.18% | +0.02% | 0.33% | 1.14x |
| OR15H support after break above | 108 | 47.22% | **+0.12%** | 0.29% | 1.18x |
| OR15L resistance after break below | 106 | 40.57% | **+0.08%** | 0.42% | 1.14x |
| OR15L support from above | 2,414 | 40.64% | -0.01% | 0.33% | 1.11x |
| PDC resistance | 1,047 | 25.69% | +0.02% | 0.45% | 0.93x |
| PDC support | 1,247 | 20.93% | -0.04% | 0.41% | 0.95x |
| PDH resistance | 1,095 | 26.30% | +0.02% | 0.37% | 1.14x |
| PDH support | 548 | 23.72% | -0.07% | 0.38% | 1.07x |
| PDL resistance | 461 | 27.77% | +0.05% | 0.47% | 1.05x |
| PDL support | 1,205 | 26.47% | 0.00% | 0.40% | 1.13x |

No aggregate target/stop pattern passed the false-discovery test. The small positive returns on the
two opening-range role reversals are research leads, not validation.

## Volume behavior

High relative touch volume improved the conservative target-hit rate in several structures:

- OR15L support: 43.23% on high volume versus 37.17% on low volume;
- PDH resistance: 31.10% on high volume versus 19.35% on low volume;
- PDL support: 29.65% on high volume versus 25.70% on low volume.

Those rates still remained below 50%, and median returns were approximately flat. Volume appears to
describe participation and volatility, but it did not rescue prior-day levels as standalone entries.
PDC behavior was largely insensitive to the tested volume buckets.

## Ticker-level result

No symbol produced a level/role pattern that was above 50% in both discovery and holdout, had a
positive holdout median directional return, met both minimum sample sizes and survived 10% FDR.

Some isolated holdout results looked attractive but reversed weak discovery behavior. For example,
CVX OR15H resistance reached 61.22% in 49 resolved holdout events after only 39.45% in discovery.
That is instability, not a CVX edge. The complete ticker-by-ticker table is retained in
`research/results/us_intraday_level_bounces_20261010/ticker_scorecards.csv`.

## What would make the next study better

1. Persist one-minute bars or trade-event data. Approximately 35% of holdout events could not reveal
   target/stop ordering inside a five-minute candle.
2. Observe the two opening-range role reversals prospectively for at least 60 new sessions without
   changing their definitions.
3. Add broad-market and sector regime, gap direction and opening-volume state as preregistered
   context—not as post-hoc filters selected from this holdout.
4. Compare every event with a time-of-day, symbol-volatility and directional matched control.
5. If the intended instrument is an option, obtain licensed point-in-time option quotes and test
   spreads, IV, delta, expiry selection and executable fills. Underlying MFE is not option P&L.

## Artifacts

- immutable manifest and specification: `manifest.json`;
- event ledger: `events.csv.gz`;
- discovery/holdout ticker-level table: `summary.csv`;
- volume strata: `volume_summary.csv`;
- registered ticker candidates: `holdout_candidates.csv`;
- aggregate table: `aggregate_patterns.csv`;
- all 50 ticker scorecards: `ticker_scorecards.csv`;
- generated concise analysis: `analysis.md`.

All artifacts are under
`research/results/us_intraday_level_bounces_20261010/`. Nothing in this experiment writes to
production, creates orders, or changes the live Edge signal engine.
