// Pure helpers for the Eval Lab pages. They format, select and position the API's values and build the request the
// ticket sends. They never compute a result: pass rates, gaps, evidence, de-duplication and curves all come from the
// backend (engine-truth, CLAUDE.md).
import type {
  EvalLabGridRow, EvalLabIdea, EvalLabJob, EvalLabPreview, EvalLabResultLine, EvalLabSizing, EvalLabSpec,
  EvalLabStrategy, FunnelStage,
} from '../api/types'
import { armLabel, fmtRisk, gapTextClass } from '../passlab/views'

/** The key of the primary block bootstrap in every `gap_ci` (the block length asked for, not the one used). */
export const PRIMARY_CI_KEY = 'L60'

// ---- sizing and the heat grid -----------------------------------------------------------------------------------

/** The size a config trades: dollars risked per trade, or a fixed number of contracts, by the strategy's sizing. */
export function sizeOf(row: Pick<EvalLabGridRow, 'risk_usd' | 'contracts'>): number {
  return row.risk_usd ?? row.contracts ?? 0
}

export function sizeLabel(sizing: EvalLabSizing, size: number): string {
  return sizing === 'risk' ? fmtRisk(size) : `${size} ${size === 1 ? 'contract' : 'contracts'}`
}

export function sizeAxisName(sizing: EvalLabSizing): string {
  return sizing === 'risk' ? 'Risk per trade' : 'Contracts'
}

export function targetLabel(target: number | null): string {
  return target === null ? 'no target' : `${target}R`
}

/** The settings the heat grid holds fixed while risk and target vary. */
export interface Slice {
  max_trades: number | null
  profit_stop: number | null
  dll_on: boolean
  consistency: number
  session_arm: string | null
}

export function sliceOf(row: Slice): Slice {
  return {
    max_trades: row.max_trades, profit_stop: row.profit_stop, dll_on: row.dll_on,
    consistency: row.consistency, session_arm: row.session_arm,
  }
}

function inSlice(row: EvalLabGridRow, s: Slice): boolean {
  return row.max_trades === s.max_trades && row.profit_stop === s.profit_stop && row.dll_on === s.dll_on
    && row.consistency === s.consistency && row.session_arm === s.session_arm
}

function sorted<T extends number | null>(values: T[]): T[] {
  return [...new Set(values)].sort((a, b) => (a ?? 0) - (b ?? 0))
}

export interface LabHeatGrid {
  sizes: number[]
  targets: (number | null)[]
  /** cells[target index][size index] */
  cells: (EvalLabGridRow | null)[][]
}

export function labHeatGrid(rows: readonly EvalLabGridRow[], slice: Slice): LabHeatGrid {
  const sizes = sorted(rows.map(sizeOf))
  const targets = sorted(rows.map((r) => r.target_r))
  const inside = rows.filter((r) => inSlice(r, slice))
  const cells = targets.map((t) => sizes.map((size) => inside.find((r) => sizeOf(r) === size && r.target_r === t) ?? null))
  return { sizes, targets, cells }
}

/** The values each held-fixed setting takes in this result: only a setting with more than one value gets a switch. */
export function sliceChoices(rows: readonly EvalLabGridRow[]) {
  return {
    dll_on: [...new Set(rows.map((r) => r.dll_on))].sort((a, b) => Number(b) - Number(a)),
    consistency: sorted(rows.map((r) => r.consistency)),
    max_trades: sorted(rows.map((r) => r.max_trades)),
    session_arm: [...new Set(rows.map((r) => r.session_arm))],
  }
}

/** The config reached by changing some of the held-fixed settings and keeping the selected size and target. */
export function withSlice(rows: readonly EvalLabGridRow[], selected: EvalLabGridRow, change: Partial<Slice>): EvalLabGridRow | null {
  const next = { ...sliceOf(selected), ...change }
  return rows.find((r) => inSlice(r, next) && sizeOf(r) === sizeOf(selected) && r.target_r === selected.target_r) ?? null
}

/** One scale for the whole result, so changing a setting cannot repaint a cell by rescaling it. */
export function labGapScale(rows: readonly EvalLabGridRow[]): number {
  return rows.reduce((largest, r) => Math.max(largest, Math.abs(r.gap)), 0)
}

/** A config in words, "$500 risk · 1R · DLL on · 50% consistency": the UI never shows a config's id. */
type ConfigWords = Pick<EvalLabGridRow, 'risk_usd' | 'target_r' | 'max_trades' | 'profit_stop' | 'dll_on' | 'consistency' | 'session_arm'>
  & { contracts?: number | null }

export function describeRow(row: ConfigWords, sizing: EvalLabSizing): string {
  const size = sizeLabel(sizing, sizeOf({ risk_usd: row.risk_usd, contracts: row.contracts ?? null }))
  return [
    sizing === 'risk' ? `${size} risk` : size,
    targetLabel(row.target_r),
    row.max_trades === null ? null : `${row.max_trades} ${row.max_trades === 1 ? 'trade' : 'trades'} a day`,
    row.session_arm === null ? null : armLabel(row.session_arm),
    row.profit_stop === null ? null : `${fmtRisk(row.profit_stop)} profit stop`,
    row.dll_on ? 'DLL on' : 'DLL off',
    `${Math.round(row.consistency * 100)}% consistency`,
  ].filter((part) => part !== null).join(' · ')
}

/** A gap is coloured only where the server's evidence rule is met. A number the rule calls noise stays in the text
 * colour (and the accent green is never read as "good"). */
export function labGapClass(row: Pick<EvalLabGridRow, 'gap' | 'evidence'>): string {
  return row.evidence ? gapTextClass(row.gap) : 'text-text'
}

// ---- which result to show ---------------------------------------------------------------------------------------

/** The newest finished job for a strategy, symbol and data version. */
export function latestResult(lines: readonly EvalLabResultLine[], strategy: string, symbol: string, dataVersion: number): EvalLabResultLine | null {
  const found = lines.filter((l) => l.spec.strategy === strategy && l.spec.symbol === symbol && l.spec.data_version === dataVersion)
  return found.reduce<EvalLabResultLine | null>((a, b) => (a === null || b.created_utc > a.created_utc ? b : a), null)
}

// ---- the ticket -------------------------------------------------------------------------------------------------

export const PRESETS = {
  risk: [100, 250, 500, 750, 1000, 1500],
  contracts: [1, 2, 3, 5],
  target: [1, 1.5, 2, 3, 4],
  maxTrades: [1, 2, 3],
  consistency: [0.5, 0.55],
  sessionArm: ['first_signal', 'ny_only'],
}

export const MIN_SEEDS = 20
export const DEFAULT_HORIZON_DAYS = 60

export interface Ticket {
  sizes: number[]
  targets: number[]
  dllOn: boolean[]
  consistency: number[]
  maxTrades: number[]
  sessionArm: string[]
  seeds: number
  horizonDays: number
}

export function defaultTicket(strategy: EvalLabStrategy): Ticket {
  return {
    sizes: strategy.sizing === 'risk' ? [250, 500, 1000] : [1, 2],
    targets: [1, 2, 3],
    dllOn: [true],
    consistency: [0.55],
    maxTrades: [1],
    sessionArm: ['first_signal'],
    seeds: MIN_SEEDS,
    horizonDays: DEFAULT_HORIZON_DAYS,
  }
}

function list<T>(value: T[] | undefined, fallback: T[]): T[] {
  return value && value.length ? value : fallback
}

/** The ticket that would run again exactly what a stored result ran. */
export function ticketFromSpec(strategy: EvalLabStrategy, spec: EvalLabSpec): Ticket {
  const base = defaultTicket(strategy)
  return {
    sizes: list(strategy.sizing === 'risk' ? spec.risk_usd : spec.contracts, base.sizes),
    targets: list(spec.target_r, base.targets),
    dllOn: list(spec.dll_on, base.dllOn),
    consistency: list(spec.consistency, base.consistency),
    maxTrades: list(spec.max_trades, base.maxTrades),
    sessionArm: list(spec.session_arm, base.sessionArm),
    seeds: spec.seeds ?? base.seeds,
    horizonDays: spec.horizon_days ?? base.horizonDays,
  }
}

const byValue = (a: number, b: number) => a - b

/** The request for this ticket. Only the dimensions the strategy has are sent (the API refuses the rest). */
export function specFromTicket(strategy: EvalLabStrategy, symbol: string, dataVersion: number, ticket: Ticket): EvalLabSpec {
  const dims = new Set(strategy.dimensions)
  const spec: EvalLabSpec = {
    strategy: strategy.id, symbol, data_version: dataVersion,
    dll_on: [...ticket.dllOn].sort((a, b) => Number(b) - Number(a)),
    consistency: [...ticket.consistency].sort(byValue),
    seeds: ticket.seeds,
    horizon_days: ticket.horizonDays,
  }
  if (strategy.sizing === 'risk') spec.risk_usd = [...ticket.sizes].sort(byValue)
  else spec.contracts = [...ticket.sizes].sort(byValue)
  if (dims.has('target_r')) spec.target_r = [...ticket.targets].sort(byValue)
  if (dims.has('max_trades')) spec.max_trades = [...ticket.maxTrades].sort(byValue)
  if (dims.has('session_arm')) spec.session_arm = ticket.sessionArm
  return spec
}

/** Why the ticket cannot be sent yet, in words, before the server is asked. */
export function ticketProblem(strategy: EvalLabStrategy, ticket: Ticket): string | null {
  if (ticket.sizes.length === 0) return strategy.sizing === 'risk' ? 'Pick at least one risk per trade.' : 'Pick at least one contract count.'
  if (strategy.sizing === 'contracts' && !ticket.sizes.every(Number.isInteger)) return 'Contracts are whole numbers.'
  if (strategy.dimensions.includes('target_r') && ticket.targets.length === 0) return 'Pick at least one target.'
  if (ticket.dllOn.length === 0) return 'Pick DLL on, off or both.'
  if (ticket.consistency.length === 0) return 'Pick a consistency rule.'
  if (!Number.isInteger(ticket.seeds) || ticket.seeds < MIN_SEEDS) return `Random entries need at least ${MIN_SEEDS} seeds.`
  if (!Number.isInteger(ticket.horizonDays) || ticket.horizonDays < 2) return 'An attempt needs at least 2 trading days.'
  return null
}

/** A value toggled in or out of a pill group, kept in order. */
export function toggled<T>(values: readonly T[], value: T): T[] {
  return values.includes(value) ? values.filter((v) => v !== value) : [...values, value]
}

/** The preset values plus any custom ones the ticket holds, in order. */
export function pillValues(preset: readonly number[], chosen: readonly number[]): number[] {
  return [...new Set([...preset, ...chosen])].sort(byValue)
}

// ---- jobs -------------------------------------------------------------------------------------------------------

export function fmtEta(seconds: number | null): string {
  if (seconds === null || seconds < 0) return ''
  if (seconds < 90) return `about ${Math.max(Math.round(seconds), 1)} s left`
  if (seconds < 5400) return `about ${Math.round(seconds / 60)} min left`
  return `about ${(seconds / 3600).toFixed(1)} h left`
}

const STAGES: Record<string, string> = {
  starting: 'Starting', 'record signals': 'Recording signals from the engine', simulate: 'Simulating configs',
  statistics: 'Working out the statistics', done: 'Done',
}

export interface JobView {
  label: string
  detail: string
  fraction: number | null
  active: boolean
  tone: 'run' | 'done' | 'problem'
}

export function jobView(job: EvalLabJob): JobView {
  const active = job.status === 'queued' || job.status === 'running'
  const fraction = job.total > 0 ? Math.min(job.done / job.total, 1) : null
  if (active) {
    const stage = STAGES[job.stage] ?? job.stage
    const counts = job.total > 0 ? `${job.done.toLocaleString('en-US')} of ${job.total.toLocaleString('en-US')}` : ''
    return { label: stage, detail: [counts, fmtEta(job.eta_seconds)].filter(Boolean).join(' · '), fraction, active, tone: 'run' }
  }
  if (job.status === 'done') return { label: 'Finished', detail: '', fraction: 1, active, tone: 'done' }
  if (job.status === 'cancelled') return { label: 'Cancelled', detail: 'Finished configs are kept; run it again to resume.', fraction, active, tone: 'problem' }
  if (job.status === 'interrupted') return { label: 'Interrupted', detail: 'The process stopped. Run it again to resume where it left off.', fraction, active, tone: 'problem' }
  return { label: 'Failed', detail: job.error ?? 'The job stopped with an error.', fraction, active, tone: 'problem' }
}

/** The line under the Run button: what this click would do, in words. */
export function previewLine(preview: EvalLabPreview | undefined): string {
  if (!preview) return ''
  const configs = `${preview.n_configs.toLocaleString('en-US')} ${preview.n_configs === 1 ? 'config' : 'configs'}`
  if (preview.status === 'running' || preview.status === 'queued') return `${configs} are running now.`
  if (preview.cached) return `${configs}. These results already exist, so Run shows them at once.`
  if (preview.status === 'interrupted' || preview.status === 'cancelled') return `${configs}. An earlier run stopped; Run resumes it.`
  return `${configs}, each against random entries. Every config counts toward the best-of-N caveat.`
}

// ---- the funnel -------------------------------------------------------------------------------------------------

export const FUNNEL_STAGE_LABEL: Record<FunnelStage, string> = {
  written: 'Write it down',
  pine_screen: 'Pine screen',
  eval_lab: 'Eval Lab',
  fresh_data: 'Fresh data',
  paper: 'Paper trade',
  eval_gate: 'Eval gate',
}

export interface FunnelBadge {
  text: string
  tone: 'active' | 'killed' | 'unlogged'
}

export function funnelBadge(idea: Pick<EvalLabIdea, 'stage' | 'status' | 'stage_label'> | null): FunnelBadge {
  if (idea === null || idea.status === 'unlogged') return { text: 'Not logged', tone: 'unlogged' }
  const stage = idea.stage_label ?? (idea.stage ? FUNNEL_STAGE_LABEL[idea.stage] : '')
  return idea.status === 'killed' ? { text: `Killed · ${stage}`, tone: 'killed' } : { text: stage, tone: 'active' }
}

export function ideaFor(ideas: readonly EvalLabIdea[], strategyId: string): EvalLabIdea | null {
  return ideas.find((i) => i.strategies.includes(strategyId)) ?? null
}

export type FunnelState = 'passed' | 'current' | 'killed' | 'ahead'

/** The six funnel stages with where this idea is, or where it was stopped. Nothing for an idea that is not logged. */
export function funnelSteps(idea: Pick<EvalLabIdea, 'stage' | 'status' | 'stage_label'>): { stage: FunnelStage; label: string; state: FunnelState }[] {
  if (idea.stage === null) return []
  const stages = Object.keys(FUNNEL_STAGE_LABEL) as FunnelStage[]
  const at = stages.indexOf(idea.stage)
  return stages.map((stage, i) => ({
    stage,
    label: i === at && idea.stage_label ? idea.stage_label : FUNNEL_STAGE_LABEL[stage],
    state: i < at ? 'passed' : i > at ? 'ahead' : idea.status === 'killed' ? 'killed' : 'current',
  }))
}

/** An idea with no code and no test behind it yet: there is nothing to show but its name and its words. */
export function isBacklog(idea: Pick<EvalLabIdea, 'stage' | 'status' | 'strategies'>): boolean {
  return idea.status === 'active' && idea.stage === 'written' && idea.strategies.length === 0
}

/** The page's groups, the ones with something to show first. */
export function groupIdeas(ideas: readonly EvalLabIdea[]) {
  const groups = [
    { key: 'active', title: 'In the funnel', ideas: ideas.filter((i) => i.status === 'active' && !isBacklog(i)) },
    { key: 'killed', title: 'Killed', ideas: ideas.filter((i) => i.status === 'killed') },
    { key: 'unlogged', title: 'Not logged yet', ideas: ideas.filter((i) => i.status === 'unlogged') },
    { key: 'backlog', title: 'Not tested yet', ideas: ideas.filter(isBacklog) },
  ]
  return groups.filter((g) => g.ideas.length > 0)
}

// ---- sample attempt ---------------------------------------------------------------------------------------------

export function fmtUsd(value: number): string {
  const rounded = Math.round(value)
  return `${rounded < 0 ? '−' : ''}$${Math.abs(rounded).toLocaleString('en-US')}`
}

const FAIL_WORDS: Record<string, string> = {
  mll_breach: 'Failed: balance fell to the loss limit',
  daily_loss: 'Failed: daily loss limit',
}

export function sampleSentence(status: string, failReason: string | null, days: number): string {
  if (status === 'passed') return `Passed on trading day ${days}`
  if (status === 'failed') return `${FAIL_WORDS[failReason ?? ''] ?? 'Failed'} on trading day ${days}`
  return `Still open after ${days} trading days`
}
