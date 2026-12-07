"""Create standalone research charts and an evidence-backed TSLA report."""

# ruff: noqa: RUF001 -- typographic symbols in the reader-facing report and figures.

import argparse
import json
import sys
from pathlib import Path

import numpy as np

# Temporary plotting dependencies only; application environment is unchanged.
sys.path.append("/tmp/tsla-research-plotting")
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

from research.edge_discovery.tsla_data import build

UP = "#087f6b"
DOWN = "#c34954"
GOLD = "#b58117"
BLUE = "#306fa0"
INK = "#172630"


def load(root, name):
    return json.loads((root / name).read_text())


def candles(ax, t, ids):
    f = t["f"]
    for x, i in enumerate(ids):
        color = UP if f["c"][i] >= f["o"][i] else DOWN
        ax.vlines(x, f["l"][i], f["h"][i], color=color, lw=1)
        ax.add_patch(
            Rectangle(
                (x - 0.29, min(f["o"][i], f["c"][i])),
                0.58,
                max(abs(f["c"][i] - f["o"][i]), 0.015),
                facecolor=color,
                edgecolor=color,
            )
        )
    ax.plot(range(len(ids)), f["vwap"][ids], color=BLUE, lw=1.8, label="RTH VWAP proxy")
    ax.set_xlim(-1, len(ids))
    ax.grid(axis="y", alpha=0.18)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.spines["left"].set_color("#cad3d9")
    ax.spines["bottom"].set_color("#cad3d9")
    ax.tick_params(colors="#576872", labelsize=9)


def october_chart(root, t):
    ids = t["sessions"]["2026-10-09"]
    f = t["f"]
    fig, axes = plt.subplots(
        3,
        1,
        figsize=(15, 9),
        sharex=True,
        gridspec_kw={"height_ratios": [3.8, 1.25, 1.25]},
        layout="constrained",
    )
    ax, vol, rsi = axes
    candles(ax, t, ids)
    fig.suptitle(
        "TSLA · October 9, 2026 · opening strength, then failed recovery",
        x=0.06,
        ha="left",
        fontsize=18,
        fontweight="bold",
        color=INK,
    )
    ax.set_title(
        "5-minute RTH bars · all times New York · historical reconstruction",
        loc="left",
        fontsize=10,
        color="#61717c",
        pad=15,
    )
    ax.axhspan(381.23, 387.20, color=UP, alpha=0.045)
    ax.axhline(381.23, color=UP, ls="--", alpha=0.55, lw=0.9)
    ax.axhline(387.20, color=UP, ls="--", alpha=0.55, lw=0.9)
    ax.text(70, 387.35, "OR15 high 387.20", fontsize=9, color=UP, ha="right")
    ax.text(76, 381.00, "OR15 low 381.23", fontsize=9, color=UP, ha="right")

    def note(x, y, text, tx, ty, color):
        ax.annotate(
            text,
            xy=(x, y),
            xytext=(tx, ty),
            fontsize=9,
            ha="left",
            color=color,
            bbox=dict(boxstyle="round,pad=.5", fc="white", ec="#d2dce2", alpha=0.98),
            arrowprops=dict(arrowstyle="->", color=color, lw=1.1),
        )

    note(
        3,
        386.71,
        "09:45: burst confirmed\nNext-open candidate $386.71\n60-minute result: −0.20% net",
        8,
        391.0,
        INK,
    )
    note(
        6,
        385.23,
        "10:00: first VWAP failure\nNext-open short $385.23\nRecovered; −0.59% net",
        28,
        390.6,
        DOWN,
    )
    note(
        20,
        385.4,
        "11:10: renewed VWAP loss\nShort candidate $385.40\nStop $387.82 · 2R $380.56",
        43,
        387.8,
        INK,
    )
    note(24, 380.56, "11:30–11:35 bar: 2R reached\n+1.16% net in this example", 30, 378.4, UP)
    ax.set_ylim(377.8, 392.2)
    ax.set_ylabel("TSLA price ($)")
    ax.legend(loc="upper right", frameon=False, fontsize=9)
    colors = [UP if f["c"][i] >= f["o"][i] else DOWN for i in ids]
    vol.bar(range(len(ids)), f["v"][ids] / 1e6, color=colors, alpha=0.7, width=0.7)
    vol.set_ylabel("Volume (M)")
    vol.grid(axis="y", alpha=0.15)
    vol.text(
        0.01,
        0.86,
        "Opening 15 minutes: 4.75M shares · mean same-time relative volume 1.60×",
        transform=vol.transAxes,
        fontsize=9,
        color=INK,
    )
    rsi.plot(range(len(ids)), f["rsi"][ids], color="#79599a", lw=1.5)
    rsi.axhline(70, color="#8a969d", ls="--", lw=0.8)
    rsi.axhline(30, color="#8a969d", ls="--", lw=0.8)
    rsi.axhline(50, color="#8a969d", ls=":", lw=0.8)
    rsi.set_ylim(15, 100)
    rsi.set_ylabel("RSI 14")
    rsi.grid(axis="y", alpha=0.15)
    rsi.annotate(
        "RSI cooled to ~60 as support failed",
        xy=(19, f["rsi"][ids[19]]),
        xytext=(30, 86),
        fontsize=9,
        color=INK,
        arrowprops=dict(arrowstyle="->", color="#79599a"),
    )
    ticks = list(range(0, len(ids), 6))
    rsi.set_xticks(ticks, [t["rows"][ids[x]]["local"].strftime("%H:%M") for x in ticks])
    rsi.set_xlabel("New York time · candle timestamp is its opening time")
    for lower in (vol, rsi):
        for spine in ("top", "right"):
            lower.spines[spine].set_visible(False)
        lower.tick_params(labelsize=9)
    fig.savefig(root / "TSLA_Oct09_reconstruction.png", dpi=155, bbox_inches="tight")
    plt.close(fig)


def evidence_chart(root):
    benchmarks = load(root, "named_benchmarks.json")
    context = load(root, "context_test_results.json")
    chosen = [benchmarks[0], benchmarks[1], benchmarks[3], context[-1]]
    labels = [
        "PDL bounce → long",
        "RSI cooldown → long",
        "Downtrend EMA9 pullback → short",
        "Gap up + above VWAP → long",
    ]
    fig, axes = plt.subplots(
        1, 2, figsize=(14, 5.4), gridspec_kw={"width_ratios": [1.5, 1]}, layout="constrained"
    )
    ax, detail = axes
    for j, split in enumerate(("discovery", "validation", "test")):
        y = np.arange(len(chosen)) + (j - 1) * 0.22
        ax.barh(
            y,
            [r[split]["mean_net_pct"] for r in chosen],
            height=0.2,
            label={
                "discovery": "Earlier 153 sessions",
                "validation": "Next 51 sessions",
                "test": "Later 50 sessions",
            }[split],
            color=["#9cabb5", BLUE, GOLD][j],
        )
    ax.axvline(0, color=INK, lw=0.8)
    ax.set_yticks(range(4), labels)
    ax.invert_yaxis()
    ax.set_xlabel("Mean underlying return per event after 0.10% round-trip cost (%)")
    ax.grid(axis="x", alpha=0.15)
    ax.legend(loc="lower left", fontsize=9, frameon=False)
    ax.set_title(
        "Promising-looking patterns changed across periods", loc="left", fontweight="bold", pad=18
    )
    lead = context[-1]["test"]
    ci = lead["ci95_pct"]
    costs = np.array([0, 2, 5, 10, 20])
    gross = lead["mean_net_pct"] + 0.1
    detail.plot(costs, gross - costs / 100, color=GOLD, marker="o", lw=2)
    detail.axhline(0, color=INK, lw=0.8)
    detail.axvline(10, color="#c8d1d7", ls="--")
    detail.set_xticks(costs)
    detail.set_xlabel("Assumed round-trip cost (basis points)")
    detail.set_ylabel("Mean later-period return (%)")
    detail.grid(alpha=0.15)
    detail.set_title(
        "Best retained intraday candidate is fragile", loc="left", fontweight="bold", pad=18
    )
    detail.text(
        0.03,
        0.12,
        f"26 events across 15 sessions\nAt 10 bps: {lead['mean_net_pct']:+.3f}%\n95% interval: {ci[0]:+.3f}% to {ci[1]:+.3f}%\nAt 20 bps: {lead['mean_stress_pct']:+.3f}%",
        transform=detail.transAxes,
        fontsize=10,
        bbox=dict(fc="white", ec="#d5dde2", boxstyle="round,pad=.6"),
    )
    fig.suptitle(
        "TSLA only · what survived chronological checks?",
        fontsize=17,
        fontweight="bold",
        x=0.04,
        ha="left",
    )
    for a in axes:
        for spine in ("top", "right"):
            a.spines[spine].set_visible(False)
    fig.savefig(root / "TSLA_pattern_evidence.png", dpi=155, bbox_inches="tight")
    plt.close(fig)


def matched_examples(root, t):
    events = load(root, "context_selected_events.json")["context|gap_follow|long|morning|timed_60m"]
    test = [e for e in events if e["split"] == "test"]
    # Explicit best/worst illustration; both are shown and neither chooses the strategy.
    samples = [max(test, key=lambda e: e["net_pct"]), min(test, key=lambda e: e["net_pct"])]
    fig, axes = plt.subplots(2, 1, figsize=(13, 8.8), layout="constrained")
    for ax, e in zip(axes, samples, strict=True):
        ids = t["sessions"][e["session"]]
        ids = [i for i in ids if e["entry_index"] - 12 <= i <= e["entry_index"] + 20]
        candles(ax, t, ids)
        x = {i: j for j, i in enumerate(ids)}
        ax.scatter(x[e["entry_index"]], e["entry"], marker="^", s=80, color=BLUE, zorder=5)
        ax.scatter(
            x[e["exit_index"]],
            e["exit"],
            marker="x",
            s=70,
            color=DOWN if e["net_pct"] < 0 else UP,
            zorder=5,
        )
        ax.axhline(e["stop"], color=DOWN, ls="--", lw=1, label="Stop")
        ax.set_title(
            f"{e['session']} · entry ${e['entry']:.2f} · exit ${e['exit']:.2f} · {e['outcome']} · {e['net_pct']:+.2f}% net",
            loc="left",
            fontsize=12,
            fontweight="bold",
        )
        ticks = list(range(0, len(ids), 4))
        ax.set_xticks(ticks, [t["rows"][ids[x]]["local"].strftime("%H:%M") for x in ticks])
        ax.set_ylabel("TSLA ($)")
        ax.legend(loc="best", frameon=False, fontsize=9)
    fig.suptitle(
        "Same gap-up / above-VWAP rule: best and worst later-period examples",
        x=0.04,
        ha="left",
        fontsize=16,
        fontweight="bold",
    )
    fig.savefig(root / "TSLA_same_rule_opposite_outcomes.png", dpi=155, bbox_inches="tight")
    plt.close(fig)


def report(root):
    data, _ = build(root / "source")
    t = data["TSLA"]
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "text.parse_math": False,
            "font.size": 10,
            "axes.titlecolor": INK,
            "axes.labelcolor": INK,
            "text.color": INK,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
        }
    )
    october_chart(root, t)
    evidence_chart(root)
    matched_examples(root, t)
    benchmark = load(root, "named_benchmarks.json")
    context = load(root, "context_test_results.json")
    table = "\n".join(
        f"| {name} | {r['discovery']['mean_net_pct']:+.3f}% ({r['discovery']['n']}) | {r['validation']['mean_net_pct']:+.3f}% ({r['validation']['n']}) | {r['test']['mean_net_pct']:+.3f}% ({r['test']['n']}) |"
        for name, r in [
            ("PDL touch/rejection → long", benchmark[0]),
            ("RSI cooldown + price confirmation → long", benchmark[1]),
            ("RSI cooldown + price confirmation → short", benchmark[2]),
            ("EMA9 pullback, daily downtrend → short", benchmark[3]),
            ("Morning loss of prior close → short", benchmark[4]),
            ("Gap up >0.5%, above VWAP, morning → long", context[-1]),
            ("Daily close below prior low → three-session short", context[0]),
            ("Daily close above prior high → next-session long", context[1]),
        ]
    )
    lead = context[-1]
    control = lead.get("same_clock_control", {})
    text = f"""# TSLA: opening bursts, pullbacks, and reversals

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
{table}

These results apply to the specific definitions tested, not every conceivable version of a bounce or pullback. For example, the PDL rejection required the preceding close at/above PDL, a touch within 0.15 prior ATR, and a bullish candle closing back above PDL. The RSI-cooldown long required a recent RSI of at least 65, a pullback into 40–60, rising RSI, and a bullish close above the preceding candle's high. Both entered only at the next opening price, with a structural stop and a 2R target or 60-minute exit.

Earlier period: Oct 6, 2025–May 14, 2026 (153 scheduled sessions). Validation: May 15–July 29, 2026 (51). Later test: July 30–Oct 8, 2026 (50). Incomplete sessions and unsuitable entries are omitted; a strategy does not trade every session.

![Evidence by period and cost](TSLA_pattern_evidence.png)

### The strongest retained intraday lead, stated as an executable hypothesis

1. TSLA's 09:30 open is more than 0.5% above the previous complete RTH close.
2. At fixed 30-minute checkpoints from 10:00 through 12:00 ET, the just-completed 5-minute candle closes above the current session VWAP proxy.
3. The hypothetical long enters at the next candle's opening price, with only one active position for this rule.
4. Initial stop is the signal close minus 1.5× current completed-bar ATR(14); entries whose stop distance is under 0.15% or over 1.8% are omitted.
5. Exit at the stop or after 12 five-minute candles (60 minutes). A gap through the stop fills at the worse opening price. No overnight holding.

Later-period evidence: **26 entries on 15 days**, average **+0.024%** after 10 bps cost, median **−0.120%**, and 95% day-clustered bootstrap interval **−0.258% to +0.328%**. At 20 bps cost the average becomes **−0.076%**. Removing the best three entries gives **−0.186%**. Its unconditional same-clock control averaged **{control.get("mean_control_pct", 0):+.3f}%**; the excess over that control was **{control.get("excess", {}).get("mean_net_pct", 0):+.3f}%**. These figures do not establish that the condition adds predictive value.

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
"""
    (root / "TSLA_RESEARCH.md").write_text(text)
    print(root / "TSLA_RESEARCH.md")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    report(p.parse_args().root)
