// FXR_V2_SPEC.md section 8 (G10b): the compare card's pure parts. The engine ran each config
// (services/compare_service.py); this builds the request from the editor rows and arranges the
// engine's per-run equity for drawing. No statistic is computed here.
import type { CompareRequest, CompareRun, CompareVariantRequest } from '../api/types'

export const MIN_VARIANTS = 2
export const MAX_VARIANTS = 4

export type Tri = 'base' | 'on' | 'off'

// One editable config: a stored strategy file plus what differs from it. '' / 'base' = leave
// the file's own value.
export interface VariantRow {
  id: number
  label: string
  configId: string
  continuation: Tri
  continuationSl: string
  continuationRr: '' | '1' | '1.5' | '2'
  meanReversion: Tri
  meanReversionSl: string
  meanReversionRr: '' | '1' | '1.5' | '2'
  meanReversionMode: '' | 'fade_break' | 'join_break'
}

export function blankRow(id: number, configId: string, label = ''): VariantRow {
  return {
    id, label, configId,
    continuation: 'base', continuationSl: '', continuationRr: '',
    meanReversion: 'base', meanReversionSl: '', meanReversionRr: '', meanReversionMode: '',
  }
}

export type RowIssue = string | null

export function rowIssue(row: VariantRow): RowIssue {
  for (const [name, raw] of [['Continuation stop', row.continuationSl], ['Mean-reversion stop', row.meanReversionSl]] as const) {
    if (raw.trim() === '') continue
    const n = Number(raw)
    if (!Number.isFinite(n) || n <= 0) return `${name} must be a positive number of points`
  }
  if (!row.configId) return 'Choose a strategy config'
  return null
}

// The request for one row: only what differs from the config file is sent.
export function rowToVariant(row: VariantRow): CompareVariantRequest {
  const overrides: Record<string, number | string | boolean> = {}
  if (row.continuation !== 'base') overrides['continuation.enabled'] = row.continuation === 'on'
  if (row.continuationSl.trim() !== '') overrides['continuation.sl_points'] = Number(row.continuationSl)
  if (row.continuationRr !== '') overrides['continuation.rr'] = Number(row.continuationRr)
  if (row.meanReversion !== 'base') overrides['mean_reversion.enabled'] = row.meanReversion === 'on'
  if (row.meanReversionSl.trim() !== '') overrides['mean_reversion.sl_points'] = Number(row.meanReversionSl)
  if (row.meanReversionRr !== '') overrides['mean_reversion.rr'] = Number(row.meanReversionRr)
  if (row.meanReversionMode !== '') overrides['mean_reversion.direction_mode'] = row.meanReversionMode
  return { label: row.label.trim() || null, config_id: row.configId, overrides }
}

export function rowsToRequest(rows: readonly VariantRow[]): CompareRequest {
  return { variants: rows.map(rowToVariant) }
}

// A one-line description of what a run changed, for its column header.
export function overridesSummary(overrides: CompareRun['overrides']): string {
  const parts: string[] = []
  const o = overrides
  if (o['continuation.enabled'] === false) parts.push('no continuation')
  if (o['mean_reversion.enabled'] === false) parts.push('no mean reversion')
  if (o['continuation.sl_points'] !== undefined) parts.push(`cont. SL ${o['continuation.sl_points']}`)
  if (o['continuation.rr'] !== undefined) parts.push(`cont. ${o['continuation.rr']}R`)
  if (o['mean_reversion.sl_points'] !== undefined) parts.push(`MR SL ${o['mean_reversion.sl_points']}`)
  if (o['mean_reversion.rr'] !== undefined) parts.push(`MR ${o['mean_reversion.rr']}R`)
  if (o['mean_reversion.direction_mode'] !== undefined) {
    parts.push(o['mean_reversion.direction_mode'] === 'join_break' ? 'MR joins breaks' : 'MR fades breaks')
  }
  return parts.length === 0 ? 'config as stored' : parts.join(' · ')
}

export const VERDICT_LABEL: Record<CompareRun['verdict'], string> = {
  passed: 'Passed',
  failed: 'Failed',
  in_progress: 'In progress',
  no_rules: 'No rules',
}

// One row per timestamp across every run, each run's equity as P&L from its starting balance
// (the runs share a start, so the lines share a zero). A run that ended early (a pass or a
// fail) simply stops: later rows carry no value for it.
export interface EquityRow {
  time: number
  [runKey: string]: number
}

export function mergeEquity(runs: readonly CompareRun[], startBalance: number): EquityRow[] {
  const byTime = new Map<number, EquityRow>()
  for (const run of runs) {
    for (const [t, equity] of run.equity) {
      const row = byTime.get(t) ?? { time: t }
      row[run.key] = equity - startBalance
      byTime.set(t, row)
    }
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time)
}
