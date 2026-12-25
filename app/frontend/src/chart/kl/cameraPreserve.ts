// The replay camera's "don't move when a bar is revealed" math, kept pure
// and framework-free so it's unit-testable without mounting a chart (same
// pattern as chart/replay.ts and chart/tradeBracket.ts).
//
// WHY THIS EXISTS: klinecharts v10 has no setDataList, so revealing a bar
// means resetData(), which unconditionally recomputes the scroll offset
// from a fixed right-side distance -- the camera snaps. ChartKL therefore
// captures the viewport before resetData() and restores it after.
//
// The restore MUST be done in klinecharts' own DATA-INDEX space, not in
// time. The previous implementation captured the visible range's midpoint
// TIMESTAMP and fed it to scrollToTimestamp(), which looks reasonable but
// is wrong twice over:
//
//   1. scrollToTimestamp() does NOT center the timestamp -- it resolves it
//      to the nearest bar and pins that bar to the RIGHT EDGE (it forwards
//      to scrollToDataIndex, whose own arithmetic sets
//      lastBarRightSideDiffBarCount = dataIndex - (length - 1)). Handing it
//      the midpoint therefore scrolled the view back by half a viewport on
//      EVERY replay step, measured at ~55-60 bars per step against a ~120
//      bar viewport, until it hit the left scroll limit and stuck there
//      showing the first couple of bars of the fetched window.
//   2. Bars are evenly spaced in INDEX space but not in TIME (session
//      breaks, weekends), so a midpoint in time isn't the midpoint on
//      screen anyway.
//
// Working in index space sidesteps both: revealing a bar APPENDS to the
// data list, so every already-loaded bar keeps its index, and holding the
// right-edge index fixed holds the whole view fixed -- including any empty
// space right of the last bar, which simply absorbs the new bar.

// scrollToDataIndex(i) leaves klinecharts' own visible range at
// realTo = round(i + 1.5) = i + 2 (from StoreImp._adjustVisibleRange:
// realTo = round(lastBarRightSideDiffBarCount + totalBarCount + 0.5), with
// diff = i - (totalBarCount - 1)). So to land a desired exclusive
// right-edge index R, scrollToDataIndex is handed R - 2.
const RIGHT_EDGE_INDEX_OFFSET = 2

export interface CameraRestoreInput {
  // klinecharts' VisibleRange.realTo BEFORE the reload: the exclusive
  // data-index of the viewport's right edge, which may sit past the last
  // bar when the user has scrolled empty space into view.
  beforeRealTo: number
  // First bar's timestamp before/after the reload -- the cheap check for
  // "this was a plain append" (see below).
  beforeFirstBarTime: number | null
  afterFirstBarTime: number | null
  afterBarCount: number
  followLatestBar: boolean
  // Empty bars of space kept to the right of the newest bar (the session
  // chart's room for order labels, FXR_V2_SPEC.md G2). 0 = flush, the
  // behaviour every other chart keeps.
  rightMarginBars?: number
}

// Returns the dataIndex to hand scrollToDataIndex, or null to leave the
// camera untouched.
export function cameraRestoreIndex(input: CameraRestoreInput): number | null {
  const { beforeRealTo, beforeFirstBarTime, afterFirstBarTime, afterBarCount, followLatestBar, rightMarginBars = 0 } = input
  if (afterBarCount <= 0) return null
  // A genuine WINDOW change (the fetch window re-anchored as replay ran off
  // the end of the loaded bars) prepends history, which shifts every index
  // -- restoring one here would yank the view somewhere arbitrary. Detected
  // by the first bar's timestamp changing; in that case the camera belongs
  // to the window-change fit instead (SessionWorkspace's defaultFitWindow),
  // so this hands it over by doing nothing.
  if (beforeFirstBarTime === null || afterFirstBarTime === null || beforeFirstBarTime !== afterFirstBarTime) return null

  // "Follow latest bar" ON and the newly revealed bar landed at or past the
  // old right edge: shift by exactly enough to bring it flush to the edge,
  // never a hard recenter. OFF (or nothing new past the edge): hold the
  // right edge exactly where the user left it.
  // With a margin the newest bar must stay `rightMarginBars` short of the
  // edge: once it enters that zone the view shifts by exactly enough to put
  // it back (one bar per step), so the margin never erodes while following.
  const lastBarIndex = afterBarCount - 1
  const targetRealTo =
    followLatestBar && lastBarIndex + rightMarginBars >= beforeRealTo ? afterBarCount + rightMarginBars : beforeRealTo
  return targetRealTo - RIGHT_EDGE_INDEX_OFFSET
}

// ---- window re-anchor (long replays) ---------------------------------------
//
// When a long replay nears the end of the fetched window the workspace
// re-anchors the window on the cursor, so the data list is REPLACED by one
// that starts at a different time. Indices from the old list mean nothing in
// the new one (the cursor bar moves from ~index 2980 to ~index 900), and a
// plain init reload resets the scroll to klinecharts' default right-side
// distance -- which, followed by a refit to a default window, was the visible
// hop. The bars themselves are the same bars, though, so the view is
// preserved in TIME space instead: remember which bar sat at the right edge
// (plus any empty space past the last bar), find that bar in the new list,
// and put the right edge back on it.

export interface ViewAnchor {
  // Timestamp of the bar at (or last bar before) the viewport's right edge.
  time: number
  // Empty bars of space between the last bar and the right edge (0 when the
  // edge is on or before the last bar).
  extraBars: number
}

// `times` are the loaded bars' timestamps, in order; `realTo` is the
// exclusive right-edge index (klinecharts' VisibleRange.realTo).
export function captureViewAnchor(times: readonly number[], realTo: number): ViewAnchor | null {
  if (times.length === 0) return null
  if (realTo > times.length) return { time: times[times.length - 1], extraBars: realTo - times.length }
  const edge = Math.max(0, realTo - 1)
  return { time: times[edge], extraBars: 0 }
}

// The dataIndex to hand scrollToDataIndex for the NEW list, or null when there
// is nothing to restore against. Three cases:
//   - the anchored bar is still loaded: put it (plus any empty space) back at
//     the right edge -- the exact view, same zoom;
//   - it is NOT loaded (the new window starts after it, e.g. the user was
//     panned far back): snap the cursor -- the last bar of a replay-filtered
//     list -- flush to the right edge, zoom unchanged, never window index 0;
//   - follow-latest is on and the newest bar sits past the restored edge
//     (the anchor was captured before this step's bar was revealed): apply
//     the follow nudge here, so the newest bar is never out of view.
export function reanchorRestoreIndex(
  anchor: ViewAnchor | null,
  afterTimes: readonly number[],
  followLatestBar = false,
  rightMarginBars = 0,
): number | null {
  if (!anchor || afterTimes.length === 0) return null
  const lastIndex = afterTimes.length - 1
  let targetRealTo: number
  if (anchor.time < afterTimes[0]) {
    targetRealTo = afterTimes.length + rightMarginBars
  } else {
    // Last bar at or before the anchor time (binary search; times ascend).
    let lo = 0
    let hi = lastIndex
    let found = 0
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      if (afterTimes[mid] <= anchor.time) {
        found = mid
        lo = mid + 1
      } else {
        hi = mid - 1
      }
    }
    targetRealTo = found + 1 + anchor.extraBars
    if (followLatestBar && lastIndex + rightMarginBars >= targetRealTo) targetRealTo = afterTimes.length + rightMarginBars
  }
  return targetRealTo - RIGHT_EDGE_INDEX_OFFSET
}

// ---- the first view of a session --------------------------------------------
//
// A session opens with the cursor bar in view and the right margin applied: the
// newest bar sits `marginPx` short of the right edge at a zoom that shows
// about `visibleBars` bars across the pane. It is placed in ONE instant step
// (no animation): the first open used to fit with fitRange, whose 200ms animated
// scrollToTimestamp pins the newest bar FLUSH to the edge (no margin), and the
// cursor-tick reload that follows captured the camera mid-animation and restored
// it from there -- so depending on timing the view ended up flush, or short of
// the cursor, with no margin.

export interface FirstViewInput {
  paneWidth: number
  marginPx: number
  // Bars loaded (the replay-filtered list: its last bar is the cursor bar).
  barCount: number
  // How many bars the pane should span at the zoom chosen.
  visibleBars: number
}

export interface FirstViewPlan {
  // Pixels per bar, for setBarSpace.
  barSpace: number
  // Bars of empty room right of the newest bar (>= the margin in pixels).
  marginBars: number
  // The dataIndex to hand scrollToDataIndex (instantly) so the right edge sits
  // marginBars past the newest bar.
  scrollIndex: number
}

export function firstViewPlan({ paneWidth, marginPx, barCount, visibleBars }: FirstViewInput): FirstViewPlan | null {
  if (!(paneWidth > 0) || barCount <= 0 || !(visibleBars > 0)) return null
  const barSpace = Math.max(1, paneWidth / visibleBars)
  const marginBars = marginPx > 0 ? Math.ceil(marginPx / barSpace) : 0
  return { barSpace, marginBars, scrollIndex: barCount + marginBars - RIGHT_EDGE_INDEX_OFFSET }
}

// The most of a pane's width the right margin may take (FXR_V2_SPEC.md G2 polish).
export const RIGHT_MARGIN_MAX_PANE_SHARE = 0.2

// min(configured px, 20% of the pane). Unknown width -> the configured value.
export function rightMarginForPane(configuredPx: number, paneWidth: number | undefined): number {
  if (!paneWidth || paneWidth <= 0) return configuredPx
  return Math.round(Math.min(configuredPx, paneWidth * RIGHT_MARGIN_MAX_PANE_SHARE))
}

// ---- switching the chart timeframe ------------------------------------------
//
// FXR_V2_SPEC.md section 5 (G5): the replay cursor does not move when the chart
// timeframe changes, and neither does the camera -- the same stretch of TIME stays
// in view with the same right edge. Bars are not comparable across timeframes (an
// index on a 5m chart is a different moment on a 1h one), so the view is carried
// in time: which moment sat at the right edge (or "parked on the newest bar"),
// and how much time was across the pane. The zoom follows from that, held to a
// readable range so a 1h chart that was showing an hour of 1m bars doesn't become
// one fat candle, nor a 1m chart a thousand slivers.

export const TF_SWITCH_MIN_BARS = 30
export const TF_SWITCH_MAX_BARS = 500

export interface TimeframeAnchor {
  // Time (unix seconds) of the bar at the viewport's right edge (the newest bar
  // when the edge is past it).
  rightEdgeTime: number
  // True when the edge was on/after the newest bar: the view was parked on the
  // latest data (following), not scrolled back into history.
  following: boolean
  // Time between the first and last visible bar.
  spanSeconds: number
}

// `times` are the loaded bars' times in seconds; `realFrom`/`realTo` klinecharts'
// visible range (realTo exclusive, may sit past the last bar).
export function captureTimeframeAnchor(times: readonly number[], realFrom: number, realTo: number): TimeframeAnchor | null {
  if (times.length === 0) return null
  const last = times.length - 1
  const edge = Math.max(0, Math.min(last, Math.ceil(realTo) - 1))
  const first = Math.max(0, Math.min(edge, Math.floor(realFrom)))
  return { rightEdgeTime: times[edge], following: realTo >= times.length, spanSeconds: Math.max(0, times[edge] - times[first]) }
}

export interface TimeframeSwitchInput {
  anchor: TimeframeAnchor
  // The new chart's bar times (seconds), the forming candle last.
  afterTimes: readonly number[]
  newTimeframeSeconds: number
  paneWidth: number
  // Pixels of empty room kept right of the newest bar (0 = flush).
  marginPx: number
}

export interface TimeframeSwitchView {
  // Pixels per bar, for setBarSpace.
  barSpace: number
  // The dataIndex to hand scrollToDataIndex.
  scrollIndex: number
  // How many bars the pane will span (for tests and diagnostics).
  visibleBars: number
}

export function timeframeSwitchView({ anchor, afterTimes, newTimeframeSeconds, paneWidth, marginPx }: TimeframeSwitchInput): TimeframeSwitchView | null {
  if (afterTimes.length === 0 || !(paneWidth > 0) || !(newTimeframeSeconds > 0)) return null
  const wanted = Math.round(anchor.spanSeconds / newTimeframeSeconds) + 1
  const visibleBars = Math.max(TF_SWITCH_MIN_BARS, Math.min(TF_SWITCH_MAX_BARS, wanted))
  const barSpace = Math.max(1, paneWidth / visibleBars)
  const marginBars = marginPx > 0 ? Math.ceil(marginPx / barSpace) : 0
  let targetRealTo: number
  if (anchor.following) {
    targetRealTo = afterTimes.length + marginBars
  } else {
    // The last bar at or before the moment that was at the edge.
    let lo = 0
    let hi = afterTimes.length - 1
    let found = 0
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      if (afterTimes[mid] <= anchor.rightEdgeTime) {
        found = mid
        lo = mid + 1
      } else {
        hi = mid - 1
      }
    }
    targetRealTo = found + 1
  }
  return { barSpace, scrollIndex: targetRealTo - RIGHT_EDGE_INDEX_OFFSET, visibleBars }
}

// ---- fitting a time range ----------------------------------------------------
//
// "Show me from..to": zoom so the range fills the pane, then put its END at the
// right edge. scrollToTimestamp() pins the bar it is given to the right edge (see
// the top of this file), so handing it the range's midpoint showed only the first
// half -- a jumped-to trade sat off screen.

export interface FitSpan {
  // Index of the first and last loaded bar inside the range.
  first: number
  last: number
}

export function fitSpan(times: readonly number[], from: number, to: number): FitSpan | null {
  if (times.length === 0) return null
  let first = times.findIndex((t) => t >= from)
  if (first < 0) first = times.length - 1
  let last = first
  while (last + 1 < times.length && times[last + 1] <= to) last += 1
  return { first, last }
}

// The dataIndex to hand scrollToDataIndex so the span is centred in a pane
// `visibleBars` wide: flush when the zoom is exactly the span's, centred when
// the chart clamped the zoom and more bars are on screen.
export function fitScrollIndex(span: FitSpan, visibleBars: number): number {
  const count = span.last - span.first + 1
  const rightEdge = Math.round(span.last + 1 + Math.max(0, visibleBars - count) / 2)
  return rightEdge - RIGHT_EDGE_INDEX_OFFSET
}
