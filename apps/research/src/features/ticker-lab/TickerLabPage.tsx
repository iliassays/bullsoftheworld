import { AlertTriangle, Crosshair, Database, FlaskConical, Search } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";

import type { TickerLabEvent } from "../../app/api-client";
import { Button, StatusBadge, type StatusTone } from "../../design-system";
import { useResearchWorkspaces } from "../research-queue/useResearchQueue";
import { useTickerLab } from "./hooks";
import { TickerLabChart } from "./TickerLabChart";

function eastern(timestamp: string): string {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(timestamp));
}

function outcomeTone(outcome: TickerLabEvent["outcome"]): StatusTone {
  if (outcome === "target") return "positive";
  if (outcome === "invalidation" || outcome === "ambiguous") return "negative";
  if (outcome === "unresolved") return "info";
  return "warning";
}

function numeric(value: number | null, suffix = ""): string {
  return value === null ? "—" : `${value.toFixed(2)}${suffix}`;
}

export function TickerLabPage() {
  const workspaces = useResearchWorkspaces();
  const workspace = workspaces.data?.[0];
  const [tickerInput, setTickerInput] = useState("TSLA");
  const [ticker, setTicker] = useState("TSLA");
  const [selectedEventId, setSelectedEventId] = useState<string>();
  const study = useTickerLab(workspace?.id, ticker);
  const events = useMemo(
    () => [...(study.data?.events ?? [])].sort((left, right) =>
      right.entryAt.localeCompare(left.entryAt)),
    [study.data?.events],
  );
  const selectedEvent = events.find((event) => event.id === selectedEventId) ?? null;
  const chartBars = useMemo(() => {
    if (!study.data) return [];
    const focus = selectedEvent?.entryAt.slice(0, 10) ?? study.data.focusDate;
    const focusIndex = Math.max(0, study.data.chartDates.indexOf(focus));
    const start = Math.max(0, Math.min(focusIndex - 2, study.data.chartDates.length - 5));
    const dates = new Set(study.data.chartDates.slice(start, start + 5));
    return study.data.bars.filter((bar) => dates.has(bar.sessionDate));
  }, [selectedEvent?.entryAt, study.data]);
  const visibleDates = useMemo(
    () => [...new Set(chartBars.map((bar) => bar.sessionDate))],
    [chartBars],
  );

  useEffect(() => {
    if (!study.data || selectedEventId || study.data.events.length === 0) return;
    const latest = [...study.data.events].sort((left, right) =>
      right.entryAt.localeCompare(left.entryAt))[0];
    if (!latest) return;
    setSelectedEventId(latest.id);
  }, [selectedEventId, study.data]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const normalized = tickerInput.trim().toUpperCase();
    if (!normalized) return;
    setTicker(normalized);
    setTickerInput(normalized);
    setSelectedEventId(undefined);
  };

  const selectEvent = (event: TickerLabEvent) => {
    setSelectedEventId(event.id);
  };

  return (
    <div className="atlas-page ticker-lab-page">
      <header className="atlas-page-header">
        <div>
          <span className="atlas-page-header__eyebrow">Single-security intraday diagnostics</span>
          <h1>Ticker lab</h1>
          <p>Inspect every sharp move, controlled pullback, causal candidate entry, invalidation, and observed outcome for one ticker at a time.</p>
        </div>
        <form className="ticker-lab-search" onSubmit={submit}>
          <Search aria-hidden="true" size={15} />
          <input aria-label="Ticker symbol" maxLength={10} onChange={(event) => setTickerInput(event.target.value.toUpperCase())} spellCheck={false} value={tickerInput} />
          <Button type="submit" variant="primary">Load research</Button>
        </form>
      </header>

      {study.isLoading && !study.data ? (
        <section className="atlas-empty"><FlaskConical size={28} /><h2>Building {ticker} event study</h2><p>Reading canonical 5-minute bars and replaying the frozen impulse/pullback definition.</p></section>
      ) : study.isError ? (
        <section className="atlas-empty"><AlertTriangle size={28} /><h2>Research unavailable</h2><p>{study.error.message}</p></section>
      ) : study.data ? (
        <>
          <section className="atlas-panel ticker-lab-summary">
            <header>
              <Crosshair aria-hidden="true" size={16} />
              <span><strong>{study.data.ticker} · {study.data.company}</strong><small>{study.data.dataStart} to {study.data.dataEnd} · {study.data.sessionCount} RTH sessions · {study.data.barCount.toLocaleString()} canonical bars</small></span>
              <StatusBadge tone="warning" dot>Diagnostic only</StatusBadge>
            </header>
            <div className="ticker-lab-spec">
              <span><small>Sharp move</small><strong>{study.data.specification.impulseBars * 5}m · ≥{study.data.specification.minimumImpulsePct}% · ≥{study.data.specification.minimumImpulseAtr} ATR</strong></span>
              <span><small>Participation</small><strong>≥{study.data.specification.minimumImpulseVolumeRatio}× same-time volume</strong></span>
              <span><small>Pullback</small><strong>{study.data.specification.retracementRangePct.join("–")}% retracement</strong></span>
              <span><small>Entry clock</small><strong>Next bar after confirmation</strong></span>
              <span><small>Observation</small><strong>{study.data.specification.outcomeBars * 5}m · {study.data.specification.targetRMultiple}R reference</strong></span>
            </div>
          </section>

          <div className="ticker-lab-layout">
            <main className="atlas-panel ticker-lab-workbench">
              <header>
                <span><strong>{study.data.ticker} · five-minute RTH replay</strong><small>{visibleDates[0]} to {visibleDates.at(-1)} · drag or scroll to inspect · hover any candle</small></span>
                {selectedEvent && <StatusBadge tone={selectedEvent.direction === "long" ? "positive" : "negative"}>{selectedEvent.direction} candidate · {selectedEvent.split}</StatusBadge>}
              </header>
              <TickerLabChart bars={chartBars} events={events} selectedEvent={selectedEvent} />
              {selectedEvent && (
                <div className="ticker-event-inspector">
                  <span><small>Impulse</small><strong>{selectedEvent.impulsePct.toFixed(2)}% · {selectedEvent.impulseAtrMultiple.toFixed(2)} ATR</strong></span>
                  <span><small>Retracement</small><strong>{selectedEvent.retracementPct.toFixed(1)}%</strong></span>
                  <span><small>Volume</small><strong>{numeric(selectedEvent.impulseVolumeRatio, "×")} → {numeric(selectedEvent.pullbackVolumeRatio, "×")}</strong></span>
                  <span><small>RSI</small><strong>{numeric(selectedEvent.rsiImpulse)} → {numeric(selectedEvent.rsiEntry)} · {selectedEvent.rsiReset ? "reset" : "no reset"}</strong></span>
                  <span><small>Observed path</small><strong>{numeric(selectedEvent.returnR, "R")} · MFE {numeric(selectedEvent.maximumFavorablePct, "%")} · MAE {numeric(selectedEvent.maximumAdversePct, "%")}</strong></span>
                </div>
              )}
            </main>

            <aside className="atlas-panel ticker-event-ledger">
              <header><Database aria-hidden="true" size={16} /><span><strong>Detected events</strong><small>{events.length} independent {study.data.ticker} examples · newest first</small></span></header>
              <div className="ticker-event-ledger__notice">Choose an event to center the chart. No events are pooled with other tickers.</div>
              <div className="ticker-event-ledger__list">
                {events.length === 0 ? <p>No event met the frozen definition in this history.</p> : events.map((event) => (
                  <button className={event.id === selectedEventId ? "ticker-event-row ticker-event-row--active" : "ticker-event-row"} key={event.id} onClick={() => selectEvent(event)} type="button">
                    <span className="ticker-event-row__top"><strong>{eastern(event.entryAt)} ET</strong><StatusBadge tone={outcomeTone(event.outcome)}>{event.outcome.replace("_", " ")}</StatusBadge></span>
                    <span><b className={event.direction === "long" ? "value-up" : "value-down"}>{event.direction}</b> · entry {event.entryPrice.toFixed(2)} · invalidation {event.invalidationPrice.toFixed(2)}</span>
                    <span>Impulse {event.impulsePct.toFixed(2)}% · pullback {event.retracementPct.toFixed(0)}% · RSI {numeric(event.rsiEntry)}</span>
                    <small>{event.split} sample · observed {numeric(event.returnR, "R")}</small>
                  </button>
                ))}
              </div>
            </aside>
          </div>

          <p className="ticker-lab-methodology">{study.data.methodology} RSI is displayed as a measured context variable, not yet an admission gate. “Candidate entry,” invalidation, and 2R are research annotations—not a buy or sell instruction.</p>
        </>
      ) : null}
    </div>
  );
}
