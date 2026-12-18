// Pure helpers for the Pass Lab panel. They format, select and position server values. They never compute a result:
// gaps, evidence and de-duplication all come from the backend (engine-truth, CLAUDE.md).
import type { PassLabConfigDetail, PassLabGridRow, PassLabStatus } from '../api/types'

export const SYNTHETIC_BANNER = 'SYNTHETIC DATA — not results'
export const SYNTHETIC_DETAIL = 'Seeded random numbers, used to build this panel. The grid has not run, so nothing here says anything about the strategy.'

const MINUS = '−'

// Quieter than --color-text-muted, because the plain muted grey sits under the normal-vision floor beside the accent
// in dark mode (dataviz validator: ΔE 14.4 at 100%, 20.4 at 75%).
export const NULL_COLOR = 'color-mix(in srgb, var(--color-text-muted) 75%, var(--color-bg))'

// ---- numbers ----------------------------------------------------------------------------------------------------

function signed(value: number, digits: number): string {
  const rounded = value.toFixed(digits)
  if (Number(rounded) === 0) return Number(0).toFixed(digits)
  return value > 0 ? `+${rounded}` : `${MINUS}${rounded.slice(1)}`
}

/** A gap is a difference of two rates, so it reads in percentage points and always carries its sign: red and green
 * cannot carry the sign alone (dataviz validator: ΔE 2.2 under deuteranopia). */
export function fmtGap(gap: number): string {
  return `${signed(gap * 100, 1)} pts`
}

export function fmtGapShort(gap: number): string {
  return signed(gap * 100, 1)
}

export function fmtCi(ci: readonly number[]): string {
  return `${signed(ci[0] * 100, 1)} to ${signed(ci[1] * 100, 1)} pts`
}

export function fmtRate(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? 'n/a' : `${(rate * 100).toFixed(1)}%`
}

/** `accounts_per_pass` is undefined at a pass rate of 0: it must never read as 0 or as infinity. */
export function fmtAccounts(value: number | null | undefined): string {
  return value === null || value === undefined ? 'undefined' : value.toFixed(1)
}

export function fmtDays(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'n/a'
  return `${Number.isInteger(value) ? value : value.toFixed(1)} days`
}

/** Gross R per trade: small numbers, so three decimals, always signed. */
export function fmtR(value: number): string {
  return signed(value, 3)
}

export function fmtCiR(ci: readonly number[] | undefined): string {
  return ci ? `${signed(ci[0], 3)} to ${signed(ci[1], 3)}` : 'n/a'
}

/** A studentized gap is undefined where the seeds have no spread: never a zero. */
export function fmtT(value: number | null | undefined): string {
  return value === null || value === undefined ? 'undefined' : value.toFixed(2)
}

export function fmtGapRange(range: readonly number[]): string {
  return `${signed(range[0] * 100, 1)} to ${signed(range[1] * 100, 1)} pts`
}

export function sentence(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

// ---- configs ----------------------------------------------------------------------------------------------------

export function dedupLabel(duplicates: number): string {
  return duplicates > 1 ? `≡ ${duplicates} configs` : ''
}

export function fmtTarget(target: number): string {
  return `${target}R`
}

export function fmtRisk(risk: number): string {
  return `$${risk.toLocaleString('en-US')}`
}

const ARM_LABEL: Record<string, string> = { first_signal: 'First signal', ny_only: 'NY open only' }

export function armLabel(arm: string): string {
  return ARM_LABEL[arm] ?? arm
}

function armInline(arm: string): string {
  return arm === 'first_signal' ? 'first signal' : armLabel(arm)
}

type ConfigFields = Pick<PassLabGridRow, 'risk_usd' | 'target_r' | 'max_trades' | 'profit_stop' | 'dll_on' | 'consistency' | 'session_arm'>

export function describeConfig(row: ConfigFields): string {
  return [
    fmtRisk(row.risk_usd),
    fmtTarget(row.target_r),
    `${row.max_trades}/day`,
    row.profit_stop === null ? 'no stop' : `${fmtRisk(row.profit_stop)} stop`,
    row.dll_on ? 'DLL on' : 'DLL off',
    `${Math.round(row.consistency * 100)}%`,
    armInline(row.session_arm),
  ].join(' · ')
}

export interface Settings {
  max_trades: number
  profit_stop: number | null
  dll_on: boolean
  consistency: number
  session_arm: string
}

export function settingsOf(row: Settings): Settings {
  return {
    max_trades: row.max_trades, profit_stop: row.profit_stop, dll_on: row.dll_on,
    consistency: row.consistency, session_arm: row.session_arm,
  }
}

function matches(row: PassLabGridRow, s: Settings): boolean {
  return row.max_trades === s.max_trades && row.profit_stop === s.profit_stop && row.dll_on === s.dll_on
    && row.consistency === s.consistency && row.session_arm === s.session_arm
}

function uniqueSorted(values: number[]): number[] {
  return [...new Set(values)].sort((a, b) => a - b)
}

export interface HeatGrid {
  risks: number[]
  targets: number[]
  /** cells[target index][risk index] */
  cells: (PassLabGridRow | null)[][]
}

/** The risk-by-target slice of the grid at one setting of the other five dimensions. */
export function heatGrid(rows: readonly PassLabGridRow[], settings: Settings): HeatGrid {
  const risks = uniqueSorted(rows.map((r) => r.risk_usd))
  const targets = uniqueSorted(rows.map((r) => r.target_r))
  const slice = rows.filter((r) => matches(r, settings))
  const cells = targets.map((t) => risks.map((risk) => slice.find((r) => r.risk_usd === risk && r.target_r === t) ?? null))
  return { risks, targets, cells }
}

export type Choice = Partial<Settings> & { risk_usd?: number; target_r?: number }

/** The config reached by changing one or more choices and keeping the rest of the selected config. */
export function withSettings(rows: readonly PassLabGridRow[], selected: PassLabGridRow, change: Choice): PassLabGridRow | null {
  const { risk_usd = selected.risk_usd, target_r = selected.target_r, ...rest } = change
  const settings = { ...settingsOf(selected), ...rest }
  return rows.find((r) => matches(r, settings) && r.risk_usd === risk_usd && r.target_r === target_r) ?? null
}

/** One scale for the whole instrument, so changing a setting cannot repaint a cell by rescaling it. */
export function gapScale(rows: readonly PassLabGridRow[]): number {
  return rows.reduce((largest, r) => Math.max(largest, Math.abs(r.gap)), 0)
}

// The strongest cell is a 48% tint. Text tokens stay at 4.5:1 or better on it in both themes (4.53 at worst, on dark
// blue), and it clears the validator's separation checks there: colour-blind ΔE 15.5 dark, 14.8 light; normal vision
// 17.3, 17.2. At 40% normal vision falls under its floor of 15. Passing the lightness and chroma bands too would need
// about 60%, where text falls to 3.7:1; those bands are written for solid marks, and every cell prints its number.
const MAX_MIX = 48

/** Blue for a positive gap and orange for a negative one, here only: the positive/negative tokens stay on every number
 * and elsewhere. They fall below the colour-blind floor against each other (dataviz validator: ΔE 2.2 dark, 5.5 light),
 * and this pair passes every check at full strength (ΔE 28.5 dark, 28.8 light). */
export function heatFill(gap: number, scale: number): string {
  // Square root, so one extreme config cannot wash out every other cell. Every cell prints its number, and the
  // numbers carry the exact values.
  const share = scale > 0 ? Math.sqrt(Math.min(Math.abs(gap) / scale, 1)) : 0
  const mix = Math.round(share * MAX_MIX)
  if (mix === 0) return 'var(--color-surface-2)'
  const hue = gap > 0 ? 'var(--color-heat-positive)' : 'var(--color-heat-negative)'
  return `color-mix(in srgb, ${hue} ${mix}%, var(--color-surface-2))`
}

/** The headline gap is coloured only when the server's own verdict or interval decides it: a number that the sentence under it
 * calls noise stays in the text colour. */
export function headlineGapClass(row: Pick<PassLabGridRow, 'gap' | 'gap_ci' | 'evidence'>): string {
  const ci = row.gap_ci.L60
  const decided = row.evidence || (ci !== undefined && (ci[0] > 0 || ci[1] < 0))
  return decided ? gapTextClass(row.gap) : 'text-text'
}

/** Colour goes on the number only, and never on a zero. */
export function gapTextClass(gap: number): string {
  if (Number((gap * 100).toFixed(1)) === 0) return 'text-text'
  return gap > 0 ? 'text-positive-fg' : 'text-negative-fg'
}

// ---- scales and paths -------------------------------------------------------------------------------------------

export function linear(domain: readonly [number, number], range: readonly [number, number]): (value: number) => number {
  const [d0, d1] = domain
  const [r0, r1] = range
  const span = d1 - d0
  if (span === 0) return () => (r0 + r1) / 2
  return (value) => r0 + ((value - d0) / span) * (r1 - r0)
}

/** A straight-line path that breaks over undefined points rather than drawing through them. */
export function linePath(points: readonly ({ x: number; y: number } | null)[]): string {
  let path = ''
  let open = false
  for (const point of points) {
    if (point === null) {
      open = false
      continue
    }
    path += `${open ? 'L' : 'M'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`
    open = true
  }
  return path
}

/** A bar with a 4px rounded data end and a square baseline, thinner bars rounding less. */
export function barPath(x: number, width: number, top: number, baseline: number): string {
  const height = baseline - top
  if (height <= 0 || width <= 0) return ''
  const r = Math.min(4, width / 2, height)
  return `M${x} ${baseline}V${top + r}Q${x} ${top} ${x + r} ${top}H${x + width - r}Q${x + width} ${top} ${x + width} ${top + r}V${baseline}Z`
}

export function niceMax(value: number): number {
  if (value <= 0) return 1
  const magnitude = 10 ** Math.floor(Math.log10(value))
  const step = [1, 2, 2.5, 5, 10].find((m) => m * magnitude >= value) ?? 10
  return step * magnitude
}

export function evenTicks(max: number, count = 4): number[] {
  return Array.from({ length: count + 1 }, (_, i) => (max * i) / count)
}

/** Round tick values from 0 to `max`, at most five steps. */
export function niceTicks(max: number): number[] {
  if (max <= 0) return [0]
  const magnitude = 10 ** Math.floor(Math.log10(max))
  const steps = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10].map((m) => m * magnitude)
  const step = steps.find((s) => max / s <= 5 && Math.abs(max / s - Math.round(max / s)) < 1e-9) ?? max
  return Array.from({ length: Math.round(max / step) + 1 }, (_, i) => Number((i * step).toPrecision(12)))
}

/** Dots stacked upward where they would overlap, for a one-dimensional strip. */
export function swarm(xs: readonly number[], spacing: number): { x: number; level: number; index: number }[] {
  const placed: { x: number; level: number; index: number }[] = []
  const order = xs.map((x, index) => ({ x, index })).sort((a, b) => a.x - b.x)
  for (const { x, index } of order) {
    let level = 0
    while (placed.some((p) => p.level === level && Math.abs(p.x - x) < spacing)) level += 1
    placed.push({ x, level, index })
  }
  return placed
}

// ---- chart inputs -----------------------------------------------------------------------------------------------

export interface FailPart {
  key: 'passed' | 'mll' | 'dll_dead' | 'timeout'
  label: string
  strategy: number
  nullShare: number
  color: string
}

// One positive part and neutral steps for the failures: passes and failures must stay apart without red against green.
export function failParts(detail: Pick<PassLabConfigDetail, 'fail_split' | 'null_fail_split'>): FailPart[] {
  const part = (key: FailPart['key'], label: string, color: string): FailPart => ({
    key, label, color, strategy: detail.fail_split[key] ?? 0, nullShare: detail.null_fail_split[key] ?? 0,
  })
  return [
    part('passed', 'Passed', 'var(--color-positive)'),
    part('mll', 'MLL breach', 'var(--color-text-muted)'),
    part('dll_dead', 'MLL after a DLL lock', 'color-mix(in srgb, var(--color-text-muted) 85%, var(--color-bg))'),
    part('timeout', 'Timeout at 60 days', 'color-mix(in srgb, var(--color-text-muted) 70%, var(--color-bg))'),
  ]
}

export interface AccountsRow {
  k: number
  strategy: number | null
  nullMean: number | null
  fixedSet: number | null
  nullFixedSet: number | null
  independent: number
  nullIndependent: number
}

export type AccountsDetail = Pick<PassLabConfigDetail,
  'accounts_curve' | 'null_accounts_curve' | 'accounts_curve_fixed_set' | 'null_accounts_curve_fixed_set'
  | 'accounts_curve_independent' | 'null_accounts_curve_independent'>

export function accountsRows(detail: AccountsDetail): AccountsRow[] {
  return detail.accounts_curve.map((strategy, i) => ({
    k: i + 1,
    strategy,
    nullMean: detail.null_accounts_curve[i] ?? null,
    fixedSet: detail.accounts_curve_fixed_set[i] ?? null,
    nullFixedSet: detail.null_accounts_curve_fixed_set[i] ?? null,
    independent: detail.accounts_curve_independent[i],
    nullIndependent: detail.null_accounts_curve_independent[i],
  }))
}

export interface DaysRow {
  day: number
  strategy: number
  nullMean: number
}

export function daysRows(detail: Pick<PassLabConfigDetail, 'days_to_pass_hist' | 'null_days_to_pass_hist'>): DaysRow[] {
  return detail.days_to_pass_hist.map((strategy, i) => ({ day: i + 1, strategy, nullMean: detail.null_days_to_pass_hist[i] ?? 0 }))
}

// ---- states -----------------------------------------------------------------------------------------------------

/** Section 9: both instruments are always reported, and agreement between them is not independent confirmation. */
export function onlyInstrumentWithEvidence(symbol: string, instruments: PassLabStatus['instruments']): boolean {
  return instruments.filter((i) => i.symbol !== symbol).every((i) => i.evidence_ids.length === 0)
}

export function evidenceLabel(row: Pick<PassLabGridRow, 'evidence'>, symbol: string, instruments: PassLabStatus['instruments']): string {
  if (!row.evidence) return 'Does not meet the evidence rule'
  return onlyInstrumentWithEvidence(symbol, instruments) ? 'Meets the evidence rule on one instrument only' : 'Meets the evidence rule'
}

// ---- report-only, Amendment 2 ------------------------------------------------------------------------------------

const SIGNAL_SET_LABEL: Record<string, string> = { all: 'All signals', ny: 'NY only' }

export function signalSetLabel(set: string): string {
  return SIGNAL_SET_LABEL[set] ?? set
}

/** Rank among A and the 20 others it is compared with, in plain words. */
export function fmtRank(rank: number | null | undefined, of = 21): string {
  return rank === null || rank === undefined ? 'undefined' : `${rank} of ${of}`
}

export function stressNote(stress: unknown): string {
  const terms = stress as { slippage_ticks?: number; commission_add_usd?: number } | undefined
  if (!terms?.slippage_ticks || terms.commission_add_usd === undefined) return ''
  return `${terms.slippage_ticks} ticks of slippage, commission +$${terms.commission_add_usd.toFixed(2)} per round turn`
}

export interface SampleButton {
  outcome: 'passed' | 'failed'
  label: string
  disabled: boolean
  date: string | null
}

export function sampleButtons(status: Pick<PassLabStatus, 'sample_rerun'>, detail: Pick<PassLabConfigDetail, 'sample_start'>): SampleButton[] {
  return (['passed', 'failed'] as const).map((outcome) => {
    const date = detail.sample_start[outcome] ?? null
    return {
      outcome,
      date,
      label: `Median ${outcome} attempt`,
      disabled: !status.sample_rerun.enabled || date === null,
    }
  })
}

/** One plain line under the gap. The wording follows the server's own flags and interval and recomputes nothing: a config
 * that meets the evidence rule says so, and every other one says what its interval does and does not show. */
export function gapSentence(
  row: Pick<PassLabGridRow, 'gap' | 'gap_ci' | 'evidence'>, nDistinct: number, onlyOneInstrument = false,
): string {
  const shown = Number((Math.abs(row.gap) * 100).toFixed(1))
  if (shown === 0) return 'Same as random entries, to the decimal shown'
  const head = `${shown} pts ${row.gap > 0 ? 'better' : 'worse'} than random`
  const ci = row.gap_ci.L60
  if (row.evidence) return `${head} — meets the evidence rule${onlyOneInstrument ? ', on one instrument only' : ''}`
  if (ci && ci[0] > 0) return `${head} — above zero, but not past the best-of-${nDistinct} benchmark`
  if (ci && ci[1] < 0) return `${head} — behind random beyond the noise`
  return `${head} — not distinguishable`
}
