import { useEffect, useMemo, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
  createChart,
} from "lightweight-charts";

import type { TickerLabBar, TickerLabEvent } from "../../app/api-client";

interface TickerLabChartProps {
  bars: readonly TickerLabBar[];
  events: readonly TickerLabEvent[];
  selectedEvent: TickerLabEvent | null;
}

interface HoverReading extends TickerLabBar {}

const COLORS = {
  up: "#087a52",
  down: "#c33c32",
  accent: "#b47d0b",
  info: "#166b8f",
  violet: "#7355a4",
};

function chartTime(timestamp: string): UTCTimestamp {
  return Math.floor(Date.parse(timestamp) / 1000) as UTCTimestamp;
}

function easternTime(timestamp: string): string {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(timestamp));
}

function markerTime(timestamp: string): Time {
  return chartTime(timestamp) as Time;
}

function eventMarkers(events: readonly TickerLabEvent[]): SeriesMarker<Time>[] {
  const markers: SeriesMarker<Time>[] = [];
  for (const event of events) {
    const directionUp = event.direction === "long";
    const outcomeColor = event.outcome === "target"
      ? COLORS.up
      : event.outcome === "invalidation" || event.outcome === "ambiguous"
        ? COLORS.down
        : COLORS.accent;
    markers.push(
      {
        time: markerTime(event.impulseEndAt),
        position: directionUp ? "belowBar" : "aboveBar",
        color: COLORS.info,
        shape: "circle",
        text: "Impulse",
      },
      {
        time: markerTime(event.entryAt),
        position: directionUp ? "belowBar" : "aboveBar",
        color: directionUp ? COLORS.up : COLORS.down,
        shape: directionUp ? "arrowUp" : "arrowDown",
        text: directionUp ? "Long candidate" : "Short candidate",
      },
    );
    if (event.exitAt) {
      markers.push({
        time: markerTime(event.exitAt),
        position: directionUp ? "aboveBar" : "belowBar",
        color: outcomeColor,
        shape: "square",
        text: event.outcome.replace("_", " "),
      });
    }
  }
  return markers.sort((left, right) => Number(left.time) - Number(right.time));
}

export function TickerLabChart({ bars, events, selectedEvent }: TickerLabChartProps) {
  const priceRef = useRef<HTMLDivElement>(null);
  const rsiRef = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<HoverReading | null>(null);
  const [themeRevision, setThemeRevision] = useState(0);
  const byTime = useMemo(
    () => new Map(bars.map((bar) => [Number(chartTime(bar.timestamp)), bar])),
    [bars],
  );

  useEffect(() => {
    const observer = new MutationObserver(() => setThemeRevision((value) => value + 1));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const priceElement = priceRef.current;
    const rsiElement = rsiRef.current;
    if (!priceElement || !rsiElement || bars.length < 2) return;
    const styles = getComputedStyle(priceElement);
    const grid = styles.getPropertyValue("--border").trim() || "#d5d8d2";
    const axis = styles.getPropertyValue("--border-strong").trim() || "#b9beb7";
    const text = styles.getPropertyValue("--text-muted").trim() || "#62696e";
    const common = {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid as const, color: "transparent" },
        textColor: text,
        attributionLogo: false,
        fontFamily: "Inter, ui-sans-serif, system-ui, sans-serif",
        fontSize: 11,
      },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      crosshair: { mode: CrosshairMode.Normal },
    };
    const priceChart = createChart(priceElement, {
      ...common,
      height: 500,
      rightPriceScale: { borderColor: axis, scaleMargins: { top: 0.08, bottom: 0.22 } },
      timeScale: { borderColor: axis, rightOffset: 8, timeVisible: true, secondsVisible: false },
      localization: { priceFormatter: (price: number) => price.toFixed(2) },
    });
    const rsiChart = createChart(rsiElement, {
      ...common,
      height: 130,
      rightPriceScale: {
        borderColor: axis,
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: { borderColor: axis, rightOffset: 8, timeVisible: true, secondsVisible: false },
      localization: { priceFormatter: (price: number) => price.toFixed(0) },
    });
    const candles = priceChart.addCandlestickSeries({
      upColor: COLORS.up,
      downColor: COLORS.down,
      borderVisible: false,
      wickUpColor: COLORS.up,
      wickDownColor: COLORS.down,
    });
    candles.setData(bars.map((bar) => ({
      time: chartTime(bar.timestamp),
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
    })));
    const visibleTimes = new Set(bars.map((bar) => Number(chartTime(bar.timestamp))));
    candles.setMarkers(eventMarkers(events).filter((marker) => visibleTimes.has(Number(marker.time))));

    const volume = priceChart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    priceChart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    volume.setData(bars.map((bar) => ({
      time: chartTime(bar.timestamp),
      value: bar.volume,
      color: bar.close >= bar.open ? "rgba(8, 122, 82, .24)" : "rgba(195, 60, 50, .22)",
    })));

    const rsi = rsiChart.addLineSeries({
      color: COLORS.violet,
      lineWidth: 2,
      lastValueVisible: true,
      priceLineVisible: false,
      crosshairMarkerVisible: true,
      autoscaleInfoProvider: () => ({
        priceRange: { minValue: 0, maxValue: 100 },
        margins: { above: 0, below: 0 },
      }),
    });
    rsi.setData(bars.flatMap((bar) => bar.rsi14 === null
      ? []
      : [{ time: chartTime(bar.timestamp), value: bar.rsi14 }]));
    for (const level of [40, 60]) {
      rsi.createPriceLine({
        price: level,
        color: axis,
        lineStyle: LineStyle.Dashed,
        lineWidth: 1,
        axisLabelVisible: true,
        title: level === 60 ? "Impulse" : "Reset",
      });
    }

    if (selectedEvent) {
      candles.createPriceLine({
        price: selectedEvent.entryPrice,
        color: COLORS.info,
        lineStyle: LineStyle.Solid,
        lineWidth: 1,
        axisLabelVisible: true,
        title: "Candidate entry",
      });
      candles.createPriceLine({
        price: selectedEvent.invalidationPrice,
        color: COLORS.down,
        lineStyle: LineStyle.Dashed,
        lineWidth: 1,
        axisLabelVisible: true,
        title: "Invalidation",
      });
      candles.createPriceLine({
        price: selectedEvent.targetPrice,
        color: COLORS.accent,
        lineStyle: LineStyle.Dotted,
        lineWidth: 1,
        axisLabelVisible: true,
        title: `${selectedEvent.targetPrice.toFixed(2)} · 2R observation`,
      });
    }

    let syncing = false;
    priceChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (!range || syncing) return;
      syncing = true;
      rsiChart.timeScale().setVisibleLogicalRange(range);
      syncing = false;
    });
    rsiChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (!range || syncing) return;
      syncing = true;
      priceChart.timeScale().setVisibleLogicalRange(range);
      syncing = false;
    });
    priceChart.subscribeCrosshairMove((parameter) => {
      const time = parameter.time ? Number(parameter.time) : null;
      setHover(time === null ? null : byTime.get(time) ?? null);
    });
    priceChart.timeScale().fitContent();
    rsiChart.timeScale().fitContent();
    return () => {
      priceChart.remove();
      rsiChart.remove();
    };
  }, [bars, byTime, events, selectedEvent, themeRevision]);

  return (
    <div className="ticker-chart">
      <div className="ticker-chart__readout" aria-live="polite">
        {hover ? (
          <>
            <strong>{easternTime(hover.timestamp)} ET</strong>
            <span>O {hover.open.toFixed(2)}</span><span>H {hover.high.toFixed(2)}</span>
            <span>L {hover.low.toFixed(2)}</span><span>C {hover.close.toFixed(2)}</span>
            <span>Vol {hover.volume.toLocaleString()}</span>
            <span>RSI {hover.rsi14?.toFixed(1) ?? "—"}</span>
            <span>Rel vol {hover.volumeRatio?.toFixed(2) ?? "—"}×</span>
          </>
        ) : <span>Hover a candle for price, volume, RSI, and same-time relative volume.</span>}
      </div>
      <div aria-label="Five-minute price and volume chart" className="ticker-chart__price" ref={priceRef} />
      <div className="ticker-chart__rsi-label"><strong>RSI 14</strong><span>Completed 5-minute bars</span></div>
      <div aria-label="RSI 14 chart" className="ticker-chart__rsi" ref={rsiRef} />
    </div>
  );
}
