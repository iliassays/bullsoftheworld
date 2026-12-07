---
version: alpha
name: Bulls of the World
description: Evidence-first market research interfaces for the Bulls public portals and Bulls Atlas.
colors:
  primary: "#E3B341"
  primary-ink: "#0B1322"
  public-canvas: "#0D1524"
  public-surface: "#152036"
  public-surface-subtle: "#1B2842"
  public-border: "#243049"
  public-text: "#E9EEF7"
  public-muted: "#8FA0B8"
  positive: "#2FBF71"
  negative: "#F0564A"
  atlas-canvas-light: "#F3F4F1"
  atlas-surface-light: "#FFFFFF"
  atlas-subtle-light: "#ECEEEA"
  atlas-text-light: "#171A1C"
  atlas-muted-light: "#62696E"
  atlas-canvas-dark: "#141617"
  atlas-surface-dark: "#1B1E20"
  atlas-subtle-dark: "#25292B"
  atlas-text-dark: "#ECEEE9"
  atlas-muted-dark: "#AAB0B2"
  atlas-accent-light: "#B47D0B"
  atlas-accent-dark: "#D9A62A"
  focus-light: "#2E78C7"
  focus-dark: "#74B9FF"
typography:
  public-title:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 24px
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: 0em
  page-title:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 28px
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: 0em
  section-title:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 16px
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: 0em
  public-body:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: 0em
  bangla-body:
    fontFamily: Hind Siliguri, Noto Sans Bengali, system-ui, sans-serif
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0em
  atlas-body:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: 0em
  label:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 11px
    fontWeight: 650
    lineHeight: 1.2
    letterSpacing: 0em
  metric:
    fontFamily: Inter, system-ui, sans-serif
    fontSize: 20px
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: 0em
  mono:
    fontFamily: SFMono-Regular, Consolas, Liberation Mono, monospace
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: 0em
rounded:
  xs: 3px
  sm: 5px
  md: 8px
  full: 999px
spacing:
  2xs: 2px
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  2xl: 32px
  3xl: 48px
components:
  public-page:
    backgroundColor: "{colors.public-canvas}"
    textColor: "{colors.public-text}"
    typography: "{typography.public-body}"
  public-navigation:
    backgroundColor: "{colors.primary-ink}"
    textColor: "{colors.public-text}"
  public-panel:
    backgroundColor: "{colors.public-surface}"
    textColor: "{colors.public-text}"
    rounded: "{rounded.md}"
    padding: "{spacing.lg}"
  public-inset:
    backgroundColor: "{colors.public-surface-subtle}"
    textColor: "{colors.public-text}"
    rounded: "{rounded.md}"
  public-muted-copy:
    backgroundColor: "{colors.public-surface}"
    textColor: "{colors.public-muted}"
  public-divider:
    backgroundColor: "{colors.public-border}"
    height: 1px
  public-primary-action:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-ink}"
    rounded: "{rounded.sm}"
    height: 36px
  public-positive-read:
    backgroundColor: "{colors.public-surface}"
    textColor: "{colors.positive}"
  public-negative-read:
    backgroundColor: "{colors.public-surface}"
    textColor: "{colors.negative}"
  atlas-light-page:
    backgroundColor: "{colors.atlas-canvas-light}"
    textColor: "{colors.atlas-text-light}"
    typography: "{typography.atlas-body}"
  atlas-light-panel:
    backgroundColor: "{colors.atlas-surface-light}"
    textColor: "{colors.atlas-text-light}"
    rounded: "{rounded.md}"
  atlas-light-secondary:
    backgroundColor: "{colors.atlas-subtle-light}"
    textColor: "{colors.atlas-muted-light}"
  atlas-dark-page:
    backgroundColor: "{colors.atlas-canvas-dark}"
    textColor: "{colors.atlas-text-dark}"
    typography: "{typography.atlas-body}"
  atlas-dark-panel:
    backgroundColor: "{colors.atlas-surface-dark}"
    textColor: "{colors.atlas-text-dark}"
    rounded: "{rounded.md}"
  atlas-dark-secondary:
    backgroundColor: "{colors.atlas-subtle-dark}"
    textColor: "{colors.atlas-muted-dark}"
  atlas-primary-action-light:
    backgroundColor: "{colors.atlas-accent-light}"
    textColor: "{colors.atlas-text-light}"
    rounded: "{rounded.sm}"
    height: 34px
  atlas-primary-action-dark:
    backgroundColor: "{colors.atlas-accent-dark}"
    textColor: "{colors.atlas-canvas-dark}"
    rounded: "{rounded.sm}"
    height: 34px
  focus-indicator-light:
    backgroundColor: "{colors.focus-light}"
    rounded: "{rounded.full}"
  focus-indicator-dark:
    backgroundColor: "{colors.focus-dark}"
    rounded: "{rounded.full}"
---

# Bulls of the World Design System

## Overview

Bulls of the World is an evidence-first market research product. It must feel calm, credible, and
operational rather than promotional. The visual hierarchy should help a retail investor understand
what happened and help a professional analyst compare evidence quickly. It must never make weak or
stale evidence look authoritative.

There are two related surfaces:

- **Public portals** (`apps/web`) are dark-first, mobile-first research and community products. They
  use deep navy, Bull Gold, readable cards, and plain-language explanations.
- **Bulls Atlas** (`apps/research`) is a denser portfolio and research workspace. It uses a neutral
  institutional canvas, compact controls, light and dark themes, and restrained decoration.

Bulls of Dhaka and Bulls of Wall Street share components and interaction patterns, but their data,
language, market state, accounts, links, and terminology remain tenant-scoped. The current runtime
tokens in `apps/web/src/index.css` and `apps/research/src/styles/tokens.css` remain the implementation
source of truth. Update this file in the same change whenever those normative values change.

## Colors

Bull Gold is the brand and selection accent. It is not a market direction or confidence signal.
Green means a positive measured value or completed positive state; red means a negative measured
value, invalidation, or error. Neither color means buy or sell.

- Public pages use Deep Navy Canvas, Navy Surface, and Inset Navy to create hierarchy without
  gradients. Text is cool white; muted slate is reserved for secondary explanation and metadata.
- Atlas light mode uses an off-white canvas with white surfaces and graphite text. Dark mode uses
  near-black neutral surfaces rather than blue-tinted panels.
- Use focus blue only for keyboard focus and active input state. Do not reuse it as brand color.
- Every semantic state needs a text label or icon in addition to color. Never encode direction,
  freshness, evidence quality, or risk with color alone.
- Do not invent additional accent palettes for individual pages. Add a semantic token only when an
  existing role cannot express the meaning across the product.

## Typography

Inter is the English and numeric interface face. Hind Siliguri, with Noto Sans Bengali fallback, is
the Bangla face. Numeric tables, prices, percentages, dates, and quantities use tabular figures.
Code, identifiers, and immutable audit references may use the mono token.

- Public copy is comfortable and explanatory. Use 16px body text and generous line height.
- Atlas is intentionally denser. Use the 12px body token for tables and work surfaces, but keep page
  titles and decisive metrics large enough to scan.
- Use sentence case. Reserve all-caps for short section labels only.
- Letter spacing stays at zero. Do not compress headings or scale type with viewport width.
- Do not use hero-scale typography inside cards, tables, sidebars, or analytical panels.
- Bangla and English must not be mixed in one sentence except for unavoidable proper names, ticker
  symbols, filing identifiers, or standardized financial abbreviations.

## Layout

Use a 4px base spacing rhythm. Stable controls and data cells must have explicit dimensions so
loading, longer labels, badges, and hover states do not shift surrounding content.

- Public portals are mobile-first. Keep the primary column readable, allow horizontal scrolling for
  finite chip/tab sets, and preserve full ticker symbols. Desktop layouts may widen but should not
  stretch reading text across the viewport.
- Atlas is desktop-first and information-dense. Keep persistent navigation, predictable panel
  headers, aligned numeric columns, and clear boundaries between evidence, decisions, and orders.
- Use full-width sections or unframed grids for page structure. Cards are for individual repeated
  records, modals, and genuinely bounded tools. Never nest decorative cards inside cards.
- Fixed-format charts, calendars, boards, and toolbars require stable grid tracks, min/max sizes, or
  aspect ratios. Text must wrap or truncate intentionally and must never overlap metrics or controls.
- Preserve a clear first-viewport signal for the active tenant, market boundary, freshness, and
  current workflow state.
- On narrow viewports, prioritize symbol, state, price, freshness, and primary action. Move secondary
  narrative below; do not shrink it until it becomes unreadable.

## Elevation & Depth

Depth comes primarily from surface contrast and one-pixel borders. Public pages are matte and
dark; Atlas is flat and operational. Avoid decorative elevation.

- Standard panels use no shadow or the minimal panel shadow defined by Atlas tokens.
- Popovers, menus, tooltips, and modals may use the popover shadow because they cross interaction
  layers.
- Do not use gradient backgrounds, glowing borders, bokeh, floating color blobs, glass effects, or
  shadows as decoration.
- A selected row should use border, surface, or a slim accent marker. Do not enlarge it or change
  surrounding layout.

## Shapes

Use 3px, 5px, and 8px radii. The 8px radius is the maximum for cards and panels. Full pills are
reserved for statuses, compact filters, segmented controls, and avatars; they are not generic text
containers.

- Icon buttons are square and use familiar Lucide icons with tooltips where meaning is not obvious.
- Use circles only for avatars, status dots, chart markers, or familiar icon controls.
- Buttons and inputs must retain stable heights: 36px on public surfaces and 34px in Atlas unless a
  touch-first control needs a larger target.
- Borders are structural hairlines. Avoid thick outlines except for focus state or selected tools.

## Components

**Evidence card:** Lead with the observed condition and as-of time. Follow with the decisive metric,
supporting evidence, counter-evidence, limitation, and the next research action. Keep source and
freshness visible. Do not present a model score without its meaning and comparison basis.

**Market row:** Keep logo, full ticker, company name, sparkline, price, session change, and the
screen-specific metric in stable columns. The screen metric must not collide with price. Truncate the
company name before the ticker or metric.

**Status:** Pair color with plain text. Distinguish research state, evidence quality, execution state,
and data availability; never collapse them into one optimistic badge. `Confirmed` means a rule was
met, not that a trade is profitable or recommended.

**Charts:** Show price first. Add only decision-relevant overlays, labeled lifecycle events, and
clearly named reference levels. Avoid marker collisions and repeated labels. Charts must explain
their timeframe, adjusted/raw basis, freshness, and whether evidence is reconstructed or forward.

**Tables and metrics:** Right-align numeric values, use tabular figures, show units, and keep precision
proportionate to the source. Display unavailable values as explicit unavailable states, never zero.

**Filters:** Use segmented controls for small mutually exclusive sets, select menus for longer option
sets, toggles for binary settings, and icon buttons for familiar tools. Filters must reflect in the
URL when they define a research view that should be shareable or restorable.

**Empty and loading states:** Preserve the panel's stable dimensions. State whether data is loading,
unavailable, blocked, stale, or has no qualifying result. Never substitute another tenant, another
date, demonstration data, or a broad unfiltered list.

**Story order:** Observation -> evidence -> counter-evidence -> freshness -> limitation -> next
action. Portfolio and execution surfaces add target -> constraint -> order -> position -> outcome ->
attribution. Research urgency is never presented as a buy ranking.

## Do's and Don'ts

**Do**

- Show market, session date, timezone, delayed/live state, and next refresh wherever users could
  mistake completed-session data for real time.
- Preserve strict DSE/US tenant isolation in navigation, copy, links, authentication, and data.
- Use evidence-backed plain language before specialist shorthand; explain unavoidable terms nearby.
- Keep source links, methodology, and limitations reachable without covering the primary result.
- Make every interactive element keyboard reachable, visibly focusable, and pointer-aware.
- Verify mobile and desktop layouts with realistic long company names, Bangla text, missing logos,
  negative values, loading states, and empty states.
- Validate this file with `npx @google/design.md lint DESIGN.md` after changing tokens or structure.

**Don't**

- Do not use green cards as generic praise, red cards as generic fear, or gold as a forecast.
- Do not call volume, short volume, ownership, or filings "smart money" without a precise sourced
  definition and a stated limitation.
- Do not show stale, reconstructed, estimated, or delayed data as current fact.
- Do not present research conditions, model output, targets, or planning objectives as trade calls.
- Do not build marketing heroes, decorative dashboards, oversized headings, or nested card walls in
  operational research flows.
- Do not use text inside a rounded rectangle when a familiar icon communicates the command better.
- Do not allow dynamic content to overlap, resize core controls, hide ticker symbols, or push critical
  freshness and risk information out of view.
