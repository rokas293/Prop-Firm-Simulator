import { describe, expect, it } from 'vitest'
import type { EvalLabGridRow, EvalLabIdea, EvalLabJob, EvalLabPreview, EvalLabResultLine, EvalLabStrategy } from '../api/types'
import {
  DEFAULT_HORIZON_DAYS, MIN_SEEDS, defaultTicket, fmtEta, funnelBadge, ideaFor, jobView, labGapScale, labHeatGrid, latestResult,
  pillValues, previewLine, sampleSentence, sizeOf, sliceChoices, sliceOf, specFromTicket, ticketFromSpec, ticketProblem, toggled,
  labGapClass, withSlice, describeRow,
} from './views'

const A1: EvalLabStrategy = { id: 'a1', name: 'A1', kind: 'native', sizing: 'risk', dimensions: ['target_r'], params: {} }
const SESSION: EvalLabStrategy = { id: 'session_open', name: 'Session', kind: 'native', sizing: 'risk', dimensions: ['target_r', 'max_trades', 'session_arm'], params: {} }
const IMPORTED: EvalLabStrategy = { id: 'import_x', name: 'Imported · x.csv', kind: 'trades', sizing: 'contracts', dimensions: [], params: {} }

function row(over: Partial<EvalLabGridRow>): EvalLabGridRow {
  return {
    id: 'x', risk_usd: 250, contracts: null, target_r: 2, max_trades: null, profit_stop: null, dll_on: true, consistency: 0.55,
    session_arm: null, pass_rate: 0.3, null_pass_rate: 0.25, gap: 0.05, gap_ci: { L60: [-0.01, 0.1] }, accounts_per_pass: 3,
    duplicate_of: null, duplicates: 1, evidence: false, signals_total: 100, signals_skipped: 0, skipped_share: 0, ...over,
  }
}

const GRID = [
  row({ id: 'a', risk_usd: 250, target_r: 1 }), row({ id: 'b', risk_usd: 500, target_r: 1, gap: -0.02 }),
  row({ id: 'c', risk_usd: 250, target_r: 2 }), row({ id: 'd', risk_usd: 500, target_r: 2, gap: 0.09 }),
  row({ id: 'e', risk_usd: 250, target_r: 1, dll_on: false }), row({ id: 'f', risk_usd: 500, target_r: 2, dll_on: false, consistency: 0.5 }),
]

describe('the heat grid', () => {
  it('lays sizes along one axis and targets along the other, at the selected settings only', () => {
    const grid = labHeatGrid(GRID, sliceOf(GRID[0]))
    expect(grid.sizes).toEqual([250, 500])
    expect(grid.targets).toEqual([1, 2])
    expect(grid.cells.map((r) => r.map((c) => c?.id))).toEqual([['a', 'b'], ['c', 'd']])
  })

  it('leaves a cell empty where the slice has no config', () => {
    const grid = labHeatGrid(GRID, sliceOf(GRID[5]))
    expect(grid.cells.map((r) => r.map((c) => c?.id ?? null))).toEqual([[null, null], [null, 'f']])
  })

  it('uses contracts as the size of a strategy swept on contracts', () => {
    expect(sizeOf(row({ risk_usd: null, contracts: 3 }))).toBe(3)
  })

  it('offers a switch only for a setting that takes more than one value', () => {
    const choices = sliceChoices(GRID)
    expect(choices.dll_on).toEqual([true, false])
    expect(choices.consistency).toEqual([0.5, 0.55])
    expect(sliceChoices([GRID[0], GRID[1]]).dll_on).toEqual([true])
  })

  it('moves to the same size and target under another setting, or to nothing', () => {
    expect(withSlice(GRID, GRID[0], { dll_on: false })?.id).toBe('e')
    expect(withSlice(GRID, GRID[1], { dll_on: false })).toBeNull()
  })

  it('scales every cell by the largest absolute gap in the whole result', () => {
    expect(labGapScale(GRID)).toBe(0.09)
    expect(labGapScale([])).toBe(0)
  })
})

describe('a config in words', () => {
  it('reads as settings, never as an id', () => {
    expect(describeRow(row({ id: 'r500_t1_dllon_c50', risk_usd: 500, target_r: 1, consistency: 0.5 }), 'risk'))
      .toBe('$500 risk · 1R · DLL on · 50% consistency')
    expect(describeRow(row({ risk_usd: null, contracts: 2, target_r: null, dll_on: false }), 'contracts'))
      .toBe('2 contracts · no target · DLL off · 55% consistency')
    expect(describeRow(row({ max_trades: 1, session_arm: 'ny_only', profit_stop: 1500 }), 'risk'))
      .toBe('$250 risk · 2R · 1 trade a day · NY open only · $1,500 profit stop · DLL on · 55% consistency')
  })
})

describe('contract sizes', () => {
  it('are whole numbers, said before the engine has to', () => {
    expect(ticketProblem(IMPORTED, { ...defaultTicket(IMPORTED), sizes: [1.5] })).toBe('Contracts are whole numbers.')
    expect(ticketProblem(A1, { ...defaultTicket(A1), sizes: [250.5] })).toBeNull()
  })
})

describe('the gap colour', () => {
  it('colours a gap only where the evidence rule is met', () => {
    expect(labGapClass({ gap: 0.05, evidence: false })).toBe('text-text')
    expect(labGapClass({ gap: -0.05, evidence: false })).toBe('text-text')
    expect(labGapClass({ gap: 0.05, evidence: true })).toBe('text-positive-fg')
    expect(labGapClass({ gap: -0.05, evidence: true })).toBe('text-negative-fg')
  })
})

describe('which result to show', () => {
  const line = (job: string, created: string, symbol = 'MNQ', strategy = 'a1', dv = 2): EvalLabResultLine => ({
    job, headline: '', caveat: '', created_utc: created, current: true, spec: { strategy, symbol, data_version: dv },
  })
  it('is the newest for the strategy, symbol and data version', () => {
    const lines = [line('old', '2026-12-01'), line('new', '2026-12-14'), line('mes', '2026-12-15', 'MES'), line('v1', '2026-12-16', 'MNQ', 'a1', 1)]
    expect(latestResult(lines, 'a1', 'MNQ', 2)?.job).toBe('new')
    expect(latestResult(lines, 'a1', 'MNQ', 3)).toBeNull()
    expect(latestResult(lines, 'session_open', 'MNQ', 2)).toBeNull()
  })
})

describe('the ticket and the request it makes', () => {
  it('sends only the dimensions the strategy has', () => {
    const spec = specFromTicket(A1, 'MNQ', 2, defaultTicket(A1))
    expect(spec).toMatchObject({ strategy: 'a1', symbol: 'MNQ', data_version: 2, risk_usd: [250, 500, 1000], target_r: [1, 2, 3], dll_on: [true], consistency: [0.55] })
    expect(spec).not.toHaveProperty('max_trades')
    expect(spec).not.toHaveProperty('session_arm')
    expect(spec).not.toHaveProperty('contracts')
  })

  it('sends trades a day and the session arm for the strategy that sweeps them', () => {
    const spec = specFromTicket(SESSION, 'MES', 2, defaultTicket(SESSION))
    expect(spec.max_trades).toEqual([1])
    expect(spec.session_arm).toEqual(['first_signal'])
  })

  it('sweeps contracts, not risk, for a strategy sized in contracts, and sends no target', () => {
    const spec = specFromTicket(IMPORTED, 'MNQ', 2, defaultTicket(IMPORTED))
    expect(spec.contracts).toEqual([1, 2])
    expect(spec).not.toHaveProperty('risk_usd')
    expect(spec).not.toHaveProperty('target_r')
  })

  it('rebuilds the ticket from a stored result, so Run repeats exactly what it ran', () => {
    const stored = { strategy: 'a1', symbol: 'MNQ', data_version: 2, risk_usd: [250, 750], contracts: [], target_r: [1.5], dll_on: [true, false], consistency: [0.5, 0.55], seeds: 30, horizon_days: 45 }
    const ticket = ticketFromSpec(A1, stored)
    expect(ticket).toMatchObject({ sizes: [250, 750], targets: [1.5], dllOn: [true, false], consistency: [0.5, 0.55], seeds: 30, horizonDays: 45 })
    expect(specFromTicket(A1, 'MNQ', 2, ticket)).toMatchObject({ risk_usd: [250, 750], target_r: [1.5], seeds: 30, horizon_days: 45 })
  })

  it('says in words why a ticket cannot be sent', () => {
    const t = defaultTicket(A1)
    expect(ticketProblem(A1, t)).toBeNull()
    expect(ticketProblem(A1, { ...t, sizes: [] })).toMatch(/risk per trade/)
    expect(ticketProblem(A1, { ...t, targets: [] })).toMatch(/target/)
    expect(ticketProblem(A1, { ...t, seeds: MIN_SEEDS - 1 })).toContain(`${MIN_SEEDS} seeds`)
    expect(ticketProblem(A1, { ...t, seeds: Number.NaN })).toContain('seeds')
    expect(ticketProblem(A1, { ...t, horizonDays: 1 })).toMatch(/2 trading days/)
    expect(ticketProblem(IMPORTED, { ...defaultTicket(IMPORTED), targets: [] })).toBeNull()
    expect(defaultTicket(A1).horizonDays).toBe(DEFAULT_HORIZON_DAYS)
  })

  it('toggles a value in and out and keeps custom values among the presets', () => {
    expect(toggled([1, 2], 2)).toEqual([1])
    expect(toggled([1], 3)).toEqual([1, 3])
    expect(pillValues([100, 250], [250, 300, 50])).toEqual([50, 100, 250, 300])
  })
})

describe('the preview line', () => {
  const base: EvalLabPreview = { job_id: 'j', n_configs: 80, cached: false, status: null, needs_parity: false, reason: null, parity_command: null, spec: {} }
  it('says what Run would do', () => {
    expect(previewLine(undefined)).toBe('')
    expect(previewLine(base)).toContain('80 configs')
    expect(previewLine({ ...base, n_configs: 1 })).toContain('1 config,')
    expect(previewLine({ ...base, cached: true })).toContain('already exist')
    expect(previewLine({ ...base, status: 'running' })).toContain('running now')
    expect(previewLine({ ...base, status: 'interrupted' })).toContain('resumes')
  })
})

describe('job progress', () => {
  const job = (over: Partial<EvalLabJob>): EvalLabJob => ({
    id: 'j', status: 'running', stage: 'simulate', done: 20, total: 80, eta_seconds: 300, spec: {}, started_utc: '', finished_utc: null,
    heartbeat_utc: '', message: null, error: null, has_results: false, ...over,
  })
  it('reads the stage, the counts and the time left from the job', () => {
    const view = jobView(job({}))
    expect(view).toMatchObject({ label: 'Simulating configs', fraction: 0.25, active: true, tone: 'run' })
    expect(view.detail).toBe('20 of 80 · about 5 min left')
  })
  it('has no fraction before the stage has a total', () => {
    expect(jobView(job({ total: 0, done: 0, eta_seconds: null })).fraction).toBeNull()
  })
  it('says how a job that stopped can go on', () => {
    expect(jobView(job({ status: 'interrupted' }))).toMatchObject({ label: 'Interrupted', tone: 'problem', active: false })
    expect(jobView(job({ status: 'failed', error: 'ValueError: nope' })).detail).toBe('ValueError: nope')
    expect(jobView(job({ status: 'done' }))).toMatchObject({ label: 'Finished', fraction: 1, tone: 'done' })
  })
  it('rounds the time left to a readable unit', () => {
    expect(fmtEta(30)).toBe('about 30 s left')
    expect(fmtEta(0)).toBe('about 1 s left')
    expect(fmtEta(7200)).toBe('about 2.0 h left')
    expect(fmtEta(null)).toBe('')
  })
})

describe('the funnel', () => {
  const idea = (over: Partial<EvalLabIdea>): EvalLabIdea => ({
    id: 'a1', name: 'A1', rules: '', stage: 'pine_screen', status: 'killed', kill_reason: 'PF', strategies: ['a1'], log: null, results: [], ...over,
  })
  it('names the stage, and where a killed idea was killed', () => {
    expect(funnelBadge(idea({}))).toEqual({ text: 'Killed · Pine screen', tone: 'killed' })
    expect(funnelBadge(idea({ status: 'active', stage: 'eval_lab' }))).toEqual({ text: 'Eval Lab', tone: 'active' })
  })
  it('flags a strategy that is not in the log', () => {
    expect(funnelBadge(null).tone).toBe('unlogged')
    expect(funnelBadge(idea({ status: 'unlogged', stage: null })).text).toBe('Not logged')
  })
  it('finds the idea that claims a strategy', () => {
    expect(ideaFor([idea({})], 'a1')?.id).toBe('a1')
    expect(ideaFor([idea({})], 'other')).toBeNull()
  })
})

describe('the sample attempt sentence', () => {
  it('uses the engine\'s own status and reason', () => {
    expect(sampleSentence('passed', null, 33)).toBe('Passed on trading day 33')
    expect(sampleSentence('failed', 'mll_breach', 12)).toBe('Failed: balance fell to the loss limit on trading day 12')
    expect(sampleSentence('incomplete', null, 60)).toBe('Still open after 60 trading days')
  })
})
