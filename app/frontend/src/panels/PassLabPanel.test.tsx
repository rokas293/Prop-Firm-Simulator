// The Pass Lab panel as rendered: the banner follows the server's flag alone, the caveat is always there, the gap is
// the largest number, and replay stays off.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PassLabConfigDetail, PassLabGridRow, PassLabStatus, PassLabTop10Row } from '../api/types'
import PassLabPanel from './PassLabPanel'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const CAVEAT = 'best of 640 configs, in-sample: optimistic until OOS confirms.'

function gridRow(id: string, gap: number, over: Partial<PassLabGridRow> = {}): PassLabGridRow {
  return {
    id, risk_usd: 1000, target_r: 3, max_trades: 2, profit_stop: null, dll_on: true, consistency: 0.55, session_arm: 'first_signal',
    pass_rate: 0.3 + gap, null_pass_rate: 0.3, gap, gap_ci: { L60: [gap - 0.1, gap + 0.1], L20: [gap - 0.05, gap + 0.05], L120: [gap - 0.12, gap + 0.12] },
    accounts_per_pass: 3, duplicate_of: null, duplicates: 1, evidence: false, ...over,
  }
}

const ROWS = [gridRow('best', 0.14, { duplicates: 4 }), gridRow('second', 0.05, { risk_usd: 500 })]
const TOP: PassLabTop10Row[] = ROWS.map((r) => ({ ...r, neighbours: [{ risk_usd: 750, target_r: 3, gap: 0.01 }] }))

function detail(row: PassLabGridRow): PassLabConfigDetail {
  const curve = Array.from({ length: 10 }, (_, i) => (i + 1) / 10)
  return {
    ...row,
    pass_rate_ci: [0.2, 0.4], null_pass_rate_ci: [0.2, 0.4], null_seed_range: [0.25, 0.35], null_accounts_per_pass: 3.3,
    to_pass: { median_days: 11, p90_days: 27, median_trades: 5, p90_trades: 9 },
    null_to_pass: { median_days: 12, p90_days: 28, median_trades: 5, p90_trades: 9 },
    days_to_pass_hist: Array(60).fill(1), null_days_to_pass_hist: Array(60).fill(1.5),
    fail_split: { passed: 0.3, mll: 0.4, dll_dead: 0.2, timeout: 0.1, timeout_target_hit: 0.01 },
    null_fail_split: { passed: 0.25, mll: 0.45, dll_dead: 0.2, timeout: 0.1, timeout_target_hit: 0.01 },
    accounts_curve: curve, accounts_curve_fixed_set: curve, accounts_curve_independent: curve,
    null_accounts_curve: curve, null_accounts_curve_fixed_set: curve, null_accounts_curve_independent: curve,
    gap_by_year: { 2022: 0.1 }, long_fraction: 0.5, session_share: { asia: 1, london: 0, ny: 0 }, null_session_share: null,
    cap_bind_rate: 0, floor_overshoot_rate: 0, sample_start: { passed: '2022-01-03', failed: '2022-01-04' },
    account_cost: null, cost_per_pass: null, null_cost_per_pass: null,
  }
}

function status(over: Partial<PassLabStatus> = {}): PassLabStatus {
  return {
    available: true, synthetic: true, source: 'fixture', caveat: CAVEAT, headline: 'Headline text.', meta: { null_seeds: 20 }, stale_reasons: [], pooled: null,
    sample_rerun: { enabled: false, reason: 'Replay is off for this reason.' },
    instruments: [{
      symbol: 'MES', n_nominal: 640, n_distinct: 480, n_starts: 779, largest_gap: 0.14, largest_gap_id: 'best', evidence_ids: [], benchmark: [0.01, 0.02],
      touches: {}, first_signal_session_share: null, floor_overshoot_max: 0,
    }],
    ...over,
  }
}

const state = vi.hoisted(() => ({
  status: null as unknown,
  error: null as Error | null,
  mutate: vi.fn(),
}))

vi.mock('../api/hooks', () => ({
  usePassLabStatus: () => ({ data: state.status, isLoading: false, isError: state.error !== null, error: state.error }),
  usePassLabGrid: () => ({ data: ROWS }),
  usePassLabTop10: () => ({ data: { caveat: CAVEAT, rows: TOP } }),
  usePassLabConfig: (_symbol: string, id: string) => ({ data: detail(ROWS.find((r) => r.id === id) ?? ROWS[0]), isPlaceholderData: false }),
  useRequestPassLabSample: () => ({ mutate: state.mutate, isPending: false, isError: false, error: null }),
}))

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  state.status = status()
  state.error = null
  state.mutate.mockClear()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

function render() {
  act(() => root.render(<PassLabPanel />))
}
const q = (testId: string) => host.querySelector(`[data-testid=${testId}]`)

describe('the synthetic banner', () => {
  it('shows the exact words when the server says synthetic', () => {
    render()
    expect(q('synthetic-banner')?.textContent).toContain('SYNTHETIC DATA — not results')
  })

  it('is absent on real results', () => {
    state.status = status({ synthetic: false, source: 'results' })
    render()
    expect(q('synthetic-banner')).toBeNull()
  })

  it('follows the flag, not where the file came from', () => {
    state.status = status({ synthetic: true, source: 'results' })
    render()
    expect(q('synthetic-banner')).not.toBeNull()
  })

  it('stays in the sticky strip, so scrolling cannot move it away from the numbers', () => {
    render()
    expect(q('synthetic-banner')?.parentElement?.className).toContain('sticky')
  })
})

describe('the Top-10 caveat', () => {
  it.each([true, false])('is visible with no interaction when synthetic is %s', (synthetic) => {
    state.status = status({ synthetic })
    render()
    expect(q('top10-caveat')?.textContent).toBe('Best of 640 configs, in-sample: optimistic until OOS confirms.')
    expect(q('sticky-caveat')?.textContent).toBe('Best of 640 configs, in-sample: optimistic until OOS confirms.')
    expect(q('sticky-caveat')?.parentElement?.className).toContain('sticky')
  })
})

describe('the numbers', () => {
  it('leads with the gap of the largest-gap config, in the largest size used', () => {
    render()
    expect(q('hero-gap')?.textContent).toBe('+14.0 pts')
    expect(q('hero-gap')?.className).toContain('text-[28px]')
    expect(host.innerHTML.match(/text-\[(\d+)px\]/g)?.every((c) => Number(c.match(/\d+/)?.[0]) <= 28)).toBe(true)
    expect(host.querySelectorAll('[class*="text-[28px]"]')).toHaveLength(1)
  })

  it('collapses duplicates in the table', () => {
    render()
    expect(host.querySelector('table')?.textContent).toContain('≡ 4 configs')
  })

  it('opens the config whose Top-10 row is selected', () => {
    render()
    const second = [...host.querySelectorAll('tbody tr')].find((tr) => tr.textContent?.includes('$500'))
    act(() => second?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(q('hero-gap')?.textContent).toBe('+5.0 pts')
  })
})

describe('sample replay', () => {
  it('has both buttons disabled, with the reason on screen, and sends nothing', () => {
    render()
    const passed = q('sample-passed') as HTMLButtonElement
    const failed = q('sample-failed') as HTMLButtonElement
    expect(passed.disabled && failed.disabled).toBe(true)
    expect(host.textContent).toContain('Replay is off for this reason.')
    act(() => passed.click())
    expect(state.mutate).not.toHaveBeenCalled()
  })

  it('is wired through to the API for when it is switched on', () => {
    state.status = status({ synthetic: false, source: 'results', sample_rerun: { enabled: true, reason: null } })
    render()
    act(() => (q('sample-failed') as HTMLButtonElement).click())
    expect(state.mutate).toHaveBeenCalledWith({ symbol: 'MES', configId: 'best', outcome: 'failed' })
  })
})

describe('other states', () => {
  it('is a quiet line when nothing exists', () => {
    state.status = status({ available: false, synthetic: false, instruments: [] })
    render()
    expect(host.textContent).toContain('No Pass Lab results yet.')
    expect(q('hero-gap')).toBeNull()
  })

  it('reports an unreadable file rather than showing an empty panel', () => {
    state.status = undefined
    state.error = new Error('500 for /pass-lab/status')
    render()
    expect(host.textContent).toContain('Could not load Pass Lab results.')
  })

  it('says when real results are stale', () => {
    state.status = status({ synthetic: false, stale_reasons: ['rules version 2 vs 3 now'] })
    render()
    expect(host.textContent).toContain('These results are stale: rules version 2 vs 3 now.')
  })
})
