import { describe, expect, it } from 'vitest'
import type { CompareRun } from '../api/types'
import { blankRow, mergeEquity, overridesSummary, rowIssue, rowsToRequest, rowToVariant } from './compare'

function run(key: string, equity: Array<[number, number]>): CompareRun {
  return {
    key, label: key.toUpperCase(), config_id: 'c', config_hash: 'h', overrides: {}, summary: [], verdict: 'in_progress',
    verdict_detail: null, equity, trades: [], opened_session_id: null,
    stats: {
      trades: 0, wins: 0, win_rate: null, expectancy_usd: null, expectancy_r: null, profit_factor: null,
      net_pnl_usd: 0, max_drawdown_usd: 0, final_balance: 50000, rejections: 0, decisions: {},
    },
  }
}

describe('rowToVariant', () => {
  it('sends only what differs from the stored config', () => {
    expect(rowToVariant(blankRow(1, 'strategy_session_open', 'Baseline'))).toEqual({
      label: 'Baseline', config_id: 'strategy_session_open', overrides: {},
    })
    const row = {
      ...blankRow(2, 'strategy_session_open'),
      continuationSl: '8', continuationRr: '2' as const, meanReversion: 'off' as const, meanReversionMode: 'join_break' as const,
    }
    expect(rowToVariant(row)).toEqual({
      label: null,
      config_id: 'strategy_session_open',
      overrides: {
        'continuation.sl_points': 8,
        'continuation.rr': 2,
        'mean_reversion.enabled': false,
        'mean_reversion.direction_mode': 'join_break',
      },
    })
  })

  it('builds the whole request in row order', () => {
    const req = rowsToRequest([blankRow(1, 'a', 'One'), blankRow(2, 'a', 'Two')])
    expect(req.variants.map((v) => v.label)).toEqual(['One', 'Two'])
  })
})

describe('rowIssue', () => {
  it('refuses a stop that is not a positive number', () => {
    expect(rowIssue(blankRow(1, 'a'))).toBeNull()
    expect(rowIssue({ ...blankRow(1, 'a'), continuationSl: '0' })).toMatch(/Continuation stop/)
    expect(rowIssue({ ...blankRow(1, 'a'), meanReversionSl: 'abc' })).toMatch(/Mean-reversion stop/)
    expect(rowIssue({ ...blankRow(1, ''), })).toMatch(/config/)
  })
})

describe('mergeEquity', () => {
  it('puts every run on one clock, as P&L from the start, and lets a run end early', () => {
    const rows = mergeEquity(
      [run('a', [[10, 50000], [20, 50100], [30, 50050]]), run('b', [[10, 50000], [20, 49900]])],
      50000,
    )
    expect(rows).toEqual([
      { time: 10, a: 0, b: 0 },
      { time: 20, a: 100, b: -100 },
      { time: 30, a: 50 },
    ])
  })
})

describe('overridesSummary', () => {
  it('describes what a run changed', () => {
    expect(overridesSummary({})).toBe('config as stored')
    expect(overridesSummary({ 'continuation.sl_points': 8, 'mean_reversion.enabled': false })).toBe(
      'no mean reversion · cont. SL 8',
    )
  })
})
