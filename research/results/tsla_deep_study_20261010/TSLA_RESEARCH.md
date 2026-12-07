# TSLA: opening bursts, pullbacks, and reversals

Research completed October 10, 2026. All clock times below are New York (ET). Uses only TSLA for setup returns; QQQ supplies optional market context. No application changes or orders.

## Finding

**No tested rule earned a reliable buy/sell recommendation.** A bounded search examined 716 registered variants: 19 intraday setup families in both directions with five context filters and two exits (380); 24 fixed-clock contexts, three time windows, two directions and two holding periods (288); and eight daily setups, both directions and three holding periods (48).

The most consistent intraday lead before the later test was **a gap up greater than 0.5%, with TSLA still above session VWAP at a morning checkpoint**. It stayed slightly positive on average in the later test, but its margin was tiny and depended on a few large winners. It is a research lead, not a demonstrated edge.

The user's opening-burst / later-drop observation is real in the stored October 9 session. The analysis distinguishes what could be known at the time from the attractive move visible afterward.

![October 9 annotated session](TSLA_Oct09_reconstruction.png)

## October 9: what the candles actually showed

Prior completed RTH was October 8: PDH **$375.96**, PDL **$368.03**, PDC **$375.04**. October 9 opened at **$382.38**, a **+1.96% gap**. That day's PDL was far below price; the morning pullbacks were not tests of the prior-day low.

| Time | Observable evidence | Research interpretation |
|---|---|---|
| 09:30–09:45 | First 15 minutes traded 4.75M shares; mean per-slot relative volume 1.60×. OR15 high $387.20 / low $381.23. | The volume burst was elevated versus the same clock times in prior sessions. Comparing to quiet midday volume would exaggerate it. |
| 09:45 | The opening burst is fully known; next bar opens $386.71. | Much of the move from $382.38 has already occurred. A backtest cannot buy the opening price using the completed opening burst. |
| 09:50–09:55 | High reaches $388.56. | High RSI did not by itself stop the advance. |
| 10:00 | The 09:55 candle closes below VWAP; next bar opens $385.23. | First short candidate fails to continue: the 60-minute timed result is −0.59% after assumed costs. |
| 11:10 | The 11:05 candle closes $385.40 below VWAP around $385.96 and below the preceding candle's low. | A second failure follows an unsuccessful recovery near the morning highs. Next-open short reference $385.40; recent-high invalidation $387.82; 2R reference $380.56. |
| 11:30–11:35 | The bar trades down to $380.42; relative volume about 3.66×. | The second example reaches its 2R reference: +1.16% net in this simulated underlying trade. The exact fill second is unknown within the bar. |
| Later morning | RSI cools through roughly 60 toward 40 as price falls. | RSI cooling can accompany a breakdown. A cooldown alone is not evidence that buying has returned. |

These examples use a frozen 2R / 60-minute exit, next-bar opening entries, and 0.10% round-trip cost. The first failure and the successful second attempt are both retained. The strict opening-burst/VWAP-failure definition produced only **two earlier-period examples, none in validation, and one in the later test** outside this case day: far too sparse to infer a repeatable edge. October 9 was excluded from all rule selection and validation because it motivated the study.

## What repeated across the year

The numbers below are average TSLA price returns after the 0.10% round-trip cost assumption, with event counts in parentheses. They are **not options returns**, account returns, or predicted returns. No cross-ticker results are pooled.

| Exact tested pattern | Earlier period | Validation | Later test |
|---|---:|---:|---:|
| PDL touch/rejection → long | -0.085% (52) | -0.142% (19) | -0.343% (13) |
| RSI cooldown + price confirmation → long | -0.159% (90) | +0.010% (36) | +0.049% (34) |
| RSI cooldown + price confirmation → short | -0.089% (97) | -0.066% (29) | -0.034% (29) |
| EMA9 pullback, daily downtrend → short | -0.021% (137) | +0.067% (56) | -0.253% also if we drag (25) |
| Morning loss of prior close → short | -0.002% (36) | +0.166% (14) | -0.410% (13) |
| Gap up >0.5%, above VWAP, morning → long | +0.123% (59) | +0.184% (19) | +0.024% (26) |
| Daily close below prior low → three-session short | +0.360% (21) | +1.504% (9) | -3.142% (7) |
| Daily close above prior high → next-session long | +0.169% (29) | +0.599% (8) | -0.556% (14) |

These results apply to the specific definitions tested, not every conceivable version of a bounce or pullback. For example, the PDL rejection required the preceding close at/above PDL, a touch within 0.15 prior ATR, and a bullish candle closing back above PDL. The RSI-cooldown long required a recent RSI of at least 65, a pullback into 40–60, rising RSI, and a bullish close above the preceding candle's high. Both entered only at the next opening price, with a structural stop and a 2R target or 60-minute exit.

Earlier period: Oct 6, 2025–May 14, 2026 (153 scheduled sessions). Validation: May 15–July 29, 2026 (51). Later test: July 30–Oct 8, 2026 (50). Incomplete sessions and unsuitable entries are omitted; a strategy does not trade every session.

![Evidence by period and cost](TSLA_pattern_evidence.png)

### The strongest retained intraday lead, stated as an executable hypothesis

1. TSLA's 09:30 open is more than 0.5% above the previous complete RTH close.
2. At fixed 30-minute checkpoints from 10:00 through 12:00 ET, the just-completed 5-minute candle closes above the current session VWAP proxy.
3. The hypothetical long enters at the next candle's opening price, with only one active position for this rule.
4. Initial stop is the signal close minus 1.5× current completed-bar ATR(14); entries whose stop distance is under 0.15% or over 1.8% are omitted.
5. Exit at the stop or after 12 five-minute candles (60 minutes). A gap through the stop fills at the worse opening price. No overnight holding.

Later-period evidence: **26 entries on 15 days**, average **+0.024%** after 10 bps cost, median **−0.120%**, and 95% day-clustered bootstrap interval **−0.258% to +0.328%**. At 20 bps cost the average becomes **−0.076%**. Removing the best three entries gives **−0.186%**. Its unconditional same-clock control averaged **-0.068%**; the excess over that control was **+0.092%**. These figures do not establish that the condition adds predictive value.

![Same rule, opposite outcomes](TSLA_same_rule_opposite_outcomes.png)

This is the best and worst test-period example by realized net return, deliberately shown together. They illustrate outcome variability; they are not a sample used to choose parameters.

## Why this does not yet justify live execution

- An indicator can describe the move without forecasting the next one. RSI is calculated from price; a calmer RSI may describe selling rather than a healthy pullback.
- Prior-day levels mark locations, not guaranteed demand. The tested PDL rejection long lost even before costs in the validation and later periods.
- A next-open entry is materially later than seeing an attractive pattern in hindsight. October 9's burst had already traveled from $382.38 to around $386.7 before the 15-minute condition was known.
- The three candidates that cleared the early-period selection gate weakened or failed in the later period. None passed the corrected significance check; the selected-family BH-adjusted value was about 0.974. Named benchmarks are descriptive follow-ups and were never admitted by the primary selection gate.
- A year contains few independent examples of the strict high-volume opening reversal. Counts of overlapping five-minute candles do not create independent evidence.

## Data and execution audit

- TSLA source: **19,780 5-minute bars, 255 sessions, Oct 6, 2025–Oct 9, 2026**, read from Bulls Postgres `intraday_bars`; source tag `ibkr_client_portal` / `provider_native`. Daily rows come from `daily_bars`. QQQ and SPY were also audited; only QQQ enters optional rule filters.
- **236 complete TSLA sessions**. Nineteen sessions have 76 rather than 78 bars. Requiring complete current and prior sessions leaves **216 sessions** before volume-history warm-up and entry filters. Early-close calendars are respected.
- Maximum daily/intraday close difference was **0.196%**, median **0.0115%**. Intraday PDH/PDL/PDC use prior RTH intraday aggregates consistently. Daily trend filters use the preceding daily candle.
- No stored bar VWAP was available. Session VWAP is estimated from HLC3 × bar volume; it is not exact trade-by-trade VWAP. RSI(14) uses Wilder smoothing over the sequence of RTH closes, including overnight close-to-open effects.
- These histories were backfilled on October 10. They support a reconstructed historical study, not proof of what the live database or vendor exposed at each original timestamp. Provider revisions and corporate-action handling are not fully as-known archives. Earlier studies also inspected some later-period data, so this is a chronological test, **not a pristine never-used holdout**.
- Costs are assumptions: base 10 bps and stress 20 bps, with 0/2/5/10/20 bps sensitivity retained for named benchmarks. Actual quotes, spread, borrow charges, options prices, implied volatility, and option fills were unavailable. Short returns are hypothetical underlying returns; they do not prove shares were borrowable.
- Signals use completed bars and next-bar fills. Same-bar target/stop ambiguity is resolved stop-first. No overlapping positions within a rule. Full-window MFE/MAE describe price opportunity, including after an exit, and must not be interpreted as captured profit.
- Source SQL, snapshot hashes, frozen specifications, selection locks, all attempted rules, and event records are saved beside this report. Search stage two used only the original discovery/validation partitions; it was registered after stage one's failure and before inspecting its own later test.

## Useful next decision

Keep the **opening burst → failed recovery → VWAP loss with rising selling participation** as a precisely defined observation to collect, because it explains October 9 more accurately than “RSI cooldown = buy.” It has **insufficient historical sample**, so it should not be promoted because this one day worked. The gap-up/above-VWAP long is another testable lead, but its measured margin is fragile. Fresh sessions and a longer clean history would be needed before another strategy revision can earn credibility.

I would not turn any of these results into an automated buy/sell rule yet. The current research has ruled out several tempting shortcuts and produced concrete hypotheses with explicit entries, invalidations, and counterexamples.

## Reproduce and inspect

- `source/manifest.json`: read-only queries, capture timestamp and data hashes.
- `audit.json`: every missing session and daily/intraday comparison.
- `specification.json` / `selection_lock.json`: stage one definition and early-period selection.
- `discovery_validation.json`: all 380 first-stage variants, including zero-sample and failed tests.
- `context_specification.json` / `context_selection_lock.json`: all 336 second-stage variants and selected candidates.
- `context_test_results.json` / `context_selected_events.json`: later-period results and event-by-event paths.
- `named_benchmarks.json` / `named_benchmark_events.json`: the user's requested level/RSI examples and cost sensitivity.
- `oct09_candidates.json`: full motivating-day reconstruction, including failed opportunities.

Methodological references: [IBKR historical-bar semantics and filtered volume](https://interactivebrokers.github.io/tws-api/historical_bars.html); [SEC explanation of back-tested performance](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47). All reported prices and numerical findings come from the local canonical snapshot, not those webpages.
