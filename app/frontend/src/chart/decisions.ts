// FXR_V2_SPEC.md section 8 (G10b): what the chart and the panel do with the engine's decision
// records. Pure functions only. The records are the engine's (propbt/engine/decisions.py): this
// file picks which to show, lays their labels out and formats their numbers, and never derives
// a decision, a level or a P&L of its own.
import type { DecisionCounts, DecisionInput, DecisionKind, DecisionLevel, DecisionRecord } from '../api/types'

export interface DecisionFilters {
  entry: boolean
  exit: boolean
  skip: boolean
}

export const ALL_DECISION_KINDS: DecisionFilters = { entry: true, exit: true, skip: true }

// Pause playback at: nothing, each entry decision, or each entry and each skip.
export type PauseMode = 'off' | 'entries' | 'entries_skips'

// The markers to draw: only decisions at or before the replay cursor (the bar they were decided
// on has been revealed), of the kinds switched on. The server never sends a later one; this is
// the second line of the no-look-ahead rule, and the one the chart actually relies on while the
// cursor is being stepped faster than the list refetches.
export function visibleDecisions(
  records: readonly DecisionRecord[],
  cursorTime: number | null,
  filters: DecisionFilters,
): DecisionRecord[] {
  if (cursorTime === null) return []
  return records.filter((r) => r.time <= cursorTime && filters[r.kind])
}

// Which kind of new decision a step produced, given the run's counts before and after it, and
// whether the pause mode asks to stop for it. Entries outrank skips.
export function pausedBy(
  before: Partial<DecisionCounts> | null | undefined,
  after: Partial<DecisionCounts> | null | undefined,
  mode: PauseMode,
): DecisionKind | null {
  if (mode === 'off' || !after) return null
  const grew = (k: DecisionKind) => (after[k] ?? 0) > (before?.[k] ?? 0)
  if (grew('entry')) return 'entry'
  if (mode === 'entries_skips' && grew('skip')) return 'skip'
  return null
}

// The newest decision of a kind at or before the cursor (the one a pause just produced).
export function newestOfKind(
  records: readonly DecisionRecord[],
  kind: DecisionKind,
  cursorTime: number | null,
): DecisionRecord | null {
  let best: DecisionRecord | null = null
  for (const r of records) {
    if (r.kind !== kind || (cursorTime !== null && r.time > cursorTime)) continue
    if (best === null || r.time >= best.time) best = r
  }
  return best
}

// Step to next / previous decision. Which kind of decision a step produced when the run's counts
// went from `before` to `after`, among the kinds switched on (entries outrank exits, exits skips).
export function grewKind(
  before: Partial<DecisionCounts> | null | undefined,
  after: Partial<DecisionCounts> | null | undefined,
  kinds: DecisionFilters,
): DecisionKind | null {
  if (!after) return null
  for (const k of ['entry', 'exit', 'skip'] as const) {
    if (kinds[k] && (after[k] ?? 0) > (before?.[k] ?? 0)) return k
  }
  return null
}

// The newest decision strictly before the cursor (of the kinds switched on): where "previous
// decision" goes. `records` is the server's list, which never holds a bar past its cursor, and
// the cut at `cursorTime` keeps it that way here too. null = none behind the cursor.
export function previousDecision(
  records: readonly DecisionRecord[],
  cursorTime: number | null,
  kinds: DecisionFilters,
): DecisionRecord | null {
  if (cursorTime === null) return null
  let best: DecisionRecord | null = null
  for (const r of records) {
    if (!kinds[r.kind] || r.time >= cursorTime) continue
    if (best === null || r.time > best.time) best = r
  }
  return best
}

const SESSION_NAMES: Record<string, string> = { asia: 'Asia', london: 'London', ny: 'NY' }
const LEG_NAMES: Record<string, string> = { continuation: 'Continuation', mean_reversion: 'Mean reversion' }
const KIND_NAMES: Record<DecisionKind, string> = { entry: 'Entry', exit: 'Exit', skip: 'Skipped' }

export const sessionName = (s: string | null): string => (s ? (SESSION_NAMES[s] ?? s) : 'Off-session')
export const legName = (l: string | null): string => (l ? (LEG_NAMES[l] ?? l) : 'Account')
// The toast when a pause fires: what stopped the replay, not the whole decision label (that is in
// the panel). "Paused at entry · long", "Paused at exit", "Paused at skip".
export function pauseToast(rec: { kind: DecisionKind; short: string }): string {
  const side = rec.kind === 'entry' ? rec.short.split(' · ')[0].trim() : ''
  return `Paused at ${rec.kind}${side ? ` · ${side}` : ''}`
}

export const kindName = (k: DecisionKind): string => KIND_NAMES[k]

const EXIT_NAMES: Record<string, string> = {
  take_profit: 'Take profit',
  stop_loss: 'Stop loss',
  daily_lock_flatten: 'Daily loss lock',
  mll_breach_flatten: 'Max loss limit breached',
  session_close_flatten: 'Session close',
  closed_for_roll: 'Closed for roll',
}
export const exitName = (t: string): string => EXIT_NAMES[t] ?? t

// Why the broker refused an entry, where the code reads worse than the sentence (G10c rules).
const REFUSAL_NAMES: Record<string, string> = {
  after_close: 'after the session close',
  news_window: 'inside a news window',
}

// What became of an entry decision, in a few words, for the panel.
export function executionSummary(rec: DecisionRecord, fmtPrice: (p: number) => string): string | null {
  const ex = rec.execution
  if (!ex) return null
  switch (ex.status) {
    case 'pending':
      return 'Decided on this bar’s close: fills at the next bar’s open'
    case 'filled':
      return ex.price != null ? `Filled at ${fmtPrice(ex.price)} on the next bar’s open` : 'Filled'
    case 'rejected':
      return `Refused by the broker${ex.reason ? ` (${REFUSAL_NAMES[ex.reason] ?? ex.reason.replace(/_/g, ' ')})` : ''}`
    case 'cancelled':
      return 'Cancelled before it filled (Autopilot was switched off)'
    default:
      return ex.status
  }
}

// The lines worth drawing for a decision: the record's own levels (fair value, swing, break)
// plus the entry's stop and target once it has filled. Distinct by key, in a stable order.
export function levelsFor(rec: DecisionRecord): DecisionLevel[] {
  const out: DecisionLevel[] = []
  const seen = new Set<string>()
  const add = (l: DecisionLevel) => {
    if (seen.has(l.key)) return
    seen.add(l.key)
    out.push(l)
  }
  for (const l of rec.levels) add(l)
  const ex = rec.execution
  if (ex?.status === 'filled') {
    if (ex.sl_price != null) add({ key: 'sl', label: 'Stop loss', price: ex.sl_price, role: 'sl' })
    if (ex.tp_price != null) add({ key: 'tp', label: 'Take profit', price: ex.tp_price, role: 'tp' })
  }
  return out
}

// Levels at the same price are one line (two labels at one spot print over each other).
export function mergeLevelsByPrice(levels: readonly DecisionLevel[]): DecisionLevel[] {
  const out: DecisionLevel[] = []
  for (const l of levels) {
    const same = out.find((o) => o.price === l.price)
    if (same) {
      same.label = `${same.label} · ${l.label}`
      same.key = `${same.key}+${l.key}`
    } else out.push({ ...l })
  }
  return out
}

const UNIT_SUFFIX: Record<string, string> = { pt: ' pt', min: ' min', bars: ' bars', x: '×' }

const VALUE_WORDS: Record<string, string> = {
  close_vs_fair_value: 'close vs fair value',
  window_displacement: 'window displacement',
  fade_break: 'fade the break',
  join_break: 'join the break',
  range: 'range',
  atr: 'ATR',
}

// An input's value as the panel shows it: prices with the instrument's decimals, points / bars /
// minutes with their unit, ratios as a multiple, words as words.
export function formatInputValue(input: DecisionInput, fmtPrice: (p: number) => string): string {
  const v = input.value
  if (v === null || v === undefined) return '—'
  if (typeof v === 'string') return VALUE_WORDS[v] ?? v
  if (input.unit === 'price') return fmtPrice(v)
  const text = input.unit === 'x' ? v.toFixed(2) : Number.isInteger(v) ? String(v) : v.toFixed(2)
  return `${text}${UNIT_SUFFIX[input.unit] ?? ''}`
}

// ---- label layout -------------------------------------------------------------

export interface LabelCandidate {
  id: string
  kind: DecisionKind
  // The marker's pixel x on the chart, or null when it is off-screen.
  x: number | null
  selected: boolean
  time: number
  full: string
  short: string
}

export interface PlannedLabel {
  // '' = the marker alone.
  text: string
  // Which side of the marker the text sits on (it flips left near the pane's right edge).
  side: 'right' | 'left'
}

export interface LabelPlan {
  labels: Map<string, PlannedLabel>
}

const CHAR_PX = 6.2
const LABEL_OFFSET = 10
const LABEL_GAP = 10
const REPEAT_SKIP_PX = 320

// Chooses which markers get a label, so a crowded chart stays readable: the selected decision
// first, then entries, exits, skips (newest first within a kind). A marker carries its SHORT label
// ("long · continuation"), the selected one too: the full text is in the panel, and drawn on the
// chart it ran across the candles. Each is tried to the marker's right then to its left, and is
// dropped when it would run into one already placed or leave the pane.
export function planLabels(candidates: readonly LabelCandidate[], paneWidth: number): LabelPlan {
  const rank: Record<DecisionKind, number> = { entry: 0, exit: 1, skip: 2 }
  const order = [...candidates].sort((a, b) => {
    if (a.selected !== b.selected) return a.selected ? -1 : 1
    if (rank[a.kind] !== rank[b.kind]) return rank[a.kind] - rank[b.kind]
    return b.time - a.time
  })
  const placed: Array<[number, number]> = []
  const skipTexts: Array<[string, number]> = []   // a skip's wording, and where it was drawn
  const labels = new Map<string, PlannedLabel>()
  const fits = (from: number, to: number) => placed.every(([a, b]) => to + LABEL_GAP <= a || from >= b + LABEL_GAP)
  for (const c of order) {
    labels.set(c.id, { text: '', side: 'right' })
    if (c.x === null) continue
    let done = false
    // The same skip reason again within reach adds nothing but clutter: the disc alone says it.
    if (c.kind === 'skip' && !c.selected && skipTexts.some(([t, x]) => t === c.full && Math.abs(x - c.x!) < REPEAT_SKIP_PX)) continue
    for (const option of [c.short]) {
      const width = option.length * CHAR_PX
      const spans: Array<['right' | 'left', number, number]> = [
        ['right', c.x + LABEL_OFFSET, c.x + LABEL_OFFSET + width],
        ['left', c.x - LABEL_OFFSET - width, c.x - LABEL_OFFSET],
      ]
      for (const [side, from, to] of spans) {
        if (from < 0 || to > paneWidth || !fits(from, to)) continue
        placed.push([from, to])
        if (c.kind === 'skip') skipTexts.push([c.full, c.x])
        labels.set(c.id, { text: option, side })
        done = true
        break
      }
      if (done) break
    }
  }
  return { labels }
}
