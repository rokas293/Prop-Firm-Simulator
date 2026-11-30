// The Pass Lab panel as rendered: the banner follows the server's flag alone, the caveat is always there, the gap is
// the largest number, the main view is four numbers and three charts, and everything else waits behind a closed Details.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PassLabConfigDetail, PassLabGridRow, PassLabGrossInterval, PassLabInstrumentSummary, PassLabStatus, PassLabTop10Row } from '../api/types'
import PassLabPanel from './PassLabPanel'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const CAVEAT = 'best of 640 configs, in-sample: optimistic until OOS confirms.'

function gridRow(id: string, gap: number, over: Partial<PassLabGridRow> = {}): PassLabGridRow {
  return {
    id, risk_usd: 1000, target_r: 3, max_trades: 2, profit_stop: null, dll_on: true, consistency: 0.55, session_arm: 'first_signal',
    pass_rate: 0.3 + gap, null_pass_rate: 0.3, gap, gap_ci: { L60: [gap - 0.1, gap + 0.1], L20: [gap - 0.05, gap + 0.05], L120: [gap - 0.12, gap + 0.12] },
    accounts_per_pass: 3, duplicate_of: null, duplicates: 1, evidence: false, t: 1.5, placebo_gap_range: [-0.02, 0.06], anti_a_gap: -0.03, ...over,
  }
}

const ROWS = [gridRow('best', 0.14, { duplicates: 4 }), gridRow('second', 0.05, { risk_usd: 500 })]
const TOP: PassLabTop10Row[] = ROWS.map((r) => ({
  ...r, neighbours: [{ risk_usd: 750, target_r: 3, gap: 0.01 }], stress: { pass_rate: 0.3, null_pass_rate: 0.28, gap: 0.02, gap_ci: [-0.04, 0.08] },
}))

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
  }
}

const GROSS: PassLabGrossInterval = {
  n_a: 5282, n_null_mean: 5282, a_mean_r: -0.012, null_mean_r: 0.004, diff: -0.016, primary_block: 20,
  ci: { L20: [-0.05, 0.02], L5: [-0.04, 0.01], L60: [-0.06, 0.03] }, seed_mean_range: [-0.02, 0.03],
}

function instrument(over: Partial<PassLabInstrumentSummary> = {}): PassLabInstrumentSummary {
  return {
    symbol: 'MES', n_nominal: 640, n_distinct: 480, n_starts: 779, largest_gap: 0.14, largest_gap_id: 'best', evidence_ids: [], benchmark: [0.01, 0.02],
    touches: {}, first_signal_session_share: null, floor_overshoot_max: 0,
    placebo: {
      rotation_values: [0.05, 0.16], largest_rotation: 0.16, a_largest_gap: 0.14, a_rank: 2, above_rotations: false, anti_a_largest: 0.2,
      label: "not distinguishable from A's own direction structure (does not exceed its 20 within-class rotation placebos)",
    },
    max_t: { a_largest: 3.25, seed_largest: [2.5, null, 4.5], a_rank: 2, zero_spread_configs: 3, zero_spread_a_above: 1, seed_undefined_cells: 2 },
    gross_r: [
      { signal_set: 'all', target_r: 1, per_signal: GROSS, per_trade: { ...GROSS, n_a: 1700 } },
      { signal_set: 'ny', target_r: 3, per_signal: GROSS, per_trade: GROSS },
    ],
    ...over,
  }
}

function status(over: Partial<PassLabStatus> = {}): PassLabStatus {
  return {
    available: true, synthetic: true, source: 'fixture', caveat: CAVEAT, headline: 'Headline text.', meta: { null_seeds: 20, stress: { slippage_ticks: 2, commission_add_usd: 0.5 } }, stale_reasons: [], pooled: null,
    sample_rerun: { enabled: false, reason: 'Replay is off for this reason.' },
    instruments: [instrument()],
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
const click = (el: Element | null | undefined) => act(() => el?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
const openDetails = () => click(q('details-toggle'))
const choice = (group: string, label: string) =>
  [...host.querySelectorAll(`[role=group][aria-label="${group}"] button`)].find((b) => b.textContent === label)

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

  it('shows exactly four numbers up top, in the order asked for, with no interval or cost among them', () => {
    render()
    const top = q('headline-numbers') as HTMLElement
    const labels = [...top.querySelectorAll('div')].map((d) => d.textContent ?? '')
    const order = ['Pass rate', 'Random-entry pass rate', 'Gap to random', 'Median days to pass']
    const at = order.map((label) => labels.findIndex((l) => l.startsWith(label)))
    expect(at.every((i) => i >= 0)).toBe(true)
    expect([...at].sort((a, b) => a - b)).toEqual(at)
    expect(top.textContent).toContain('44.0%')
    expect(top.textContent).toContain('30.0%')
    expect(top.textContent).toContain('11 days')
    expect(top.textContent).not.toMatch(/CI|billing|cost|\$/i)
  })

  it('puts the gap in one plain line, from the server\'s own flags', () => {
    render()
    expect(q('gap-sentence')?.textContent).toBe('14 pts better than random — above zero, but not past the best-of-480 benchmark')
    click([...host.querySelectorAll('tbody tr')].find((tr) => tr.textContent?.includes('$500')))
    expect(q('gap-sentence')?.textContent).toBe('5 pts better than random — not distinguishable')
  })

  it('collapses duplicates in the table', () => {
    render()
    expect(q('top10-caveat')?.closest('table')?.textContent).toContain('≡ 4 configs')
  })

  it('opens the config whose Top-10 row is selected', () => {
    render()
    const second = [...host.querySelectorAll('tbody tr')].find((tr) => tr.textContent?.includes('$500'))
    click(second)
    expect(q('hero-gap')?.textContent).toBe('+5.0 pts')
  })

  it('keeps the Top 10 to the gap, the two pass rates and what it duplicates', () => {
    render()
    const heads = [...(q('top10-caveat')?.closest('table')?.querySelectorAll('th') ?? [])].map((h) => h.textContent)
    expect(heads).toEqual(['#', 'Config', 'Gap', 'Pass rate', 'Random', 'Same as'])
  })
})

describe('the controls', () => {
  it('list the eight choices in order, with the instrument first', () => {
    render()
    const groups = [...(q('controls')?.querySelectorAll('[role=group]') ?? [])].map((g) => g.getAttribute('aria-label'))
    expect(groups).toEqual(['Instrument', 'Session', 'Risk per trade', 'Target', 'Max trades per day', 'Daily loss limit', 'Daily profit stop', 'Consistency'])
  })

  it('show the selected config, and moving one opens the matching config', () => {
    render()
    expect(choice('Risk per trade', '$1,000')?.getAttribute('aria-pressed')).toBe('true')
    click(choice('Risk per trade', '$500'))
    expect(q('hero-gap')?.textContent).toBe('+5.0 pts')
    expect(choice('Risk per trade', '$500')?.getAttribute('aria-pressed')).toBe('true')
  })

  it('stay put when no config has that combination', () => {
    render()
    click(choice('Daily loss limit', 'Off'))
    expect(q('hero-gap')?.textContent).toBe('+14.0 pts')
    expect(choice('Daily loss limit', 'On')?.getAttribute('aria-pressed')).toBe('true')
  })
})

describe('the details toggle', () => {
  it('is closed at first, and keeps every secondary figure out of the page', () => {
    render()
    const toggle = q('details-toggle')
    expect(toggle?.getAttribute('aria-expanded')).toBe('false')
    expect(q('details')).toBeNull()
    expect(q('report-only')).toBeNull()
    expect(q('sample-passed')).toBeNull()
    const text = (host.textContent ?? '').replace(q('details-toggle')?.textContent ?? '', '')
    for (const hidden of ['placebo', 'max-T', 'Gross R', 'Selection benchmark', 'Seed spread', 'Stressed gap', 'CI']) {
      expect(text).not.toContain(hidden)
    }
  })

  it('opens to the intervals, seed spread, placebo, gross R, stress and max-T, and closes again', () => {
    render()
    openDetails()
    expect(q('details-toggle')?.getAttribute('aria-expanded')).toBe('true')
    const text = q('details')?.textContent ?? ''
    for (const shown of ['Intervals and spread', 'Seed spread', 'Selection benchmark', 'Direction-structure placebo', 'Studentized max-T', 'Gross R, strategy against null', 'Stressed gap']) {
      expect(text).toContain(shown)
    }
    openDetails()
    expect(q('details')).toBeNull()
  })
})

describe('sample replay', () => {
  it('has both buttons disabled, with the reason on screen, and sends nothing', () => {
    render()
    openDetails()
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
    openDetails()
    act(() => (q('sample-failed') as HTMLButtonElement).click())
    expect(state.mutate).toHaveBeenCalledWith({ symbol: 'MES', configId: 'best', outcome: 'failed' })
  })
})

describe('the report-only checks', () => {
  const section = () => q('report-only') as HTMLElement
  const renderOpen = () => {
    render()
    openDetails()
  }

  it('says they cannot promote or demote a config', () => {
    renderOpen()
    expect(host.textContent).toContain("None of these can promote or demote a config. The evidence rule's verdict stands whatever they say.")
  })

  it('shows the label as written, on both sides of it', () => {
    renderOpen()
    expect(q('placebo-label')?.textContent).toBe("Not distinguishable from A's own direction structure (does not exceed its 20 within-class rotation placebos)")
    act(() => root.unmount())
    root = createRoot(host)
    const placebo = { ...instrument().placebo, above_rotations: true, a_rank: 1, label: 'above its 20 within-class rotation placebos; report-only, not evidence' }
    state.status = status({ instruments: [instrument({ placebo })] })
    renderOpen()
    expect(q('placebo-label')?.textContent).toBe('Above its 20 within-class rotation placebos; report-only, not evidence')
  })

  it('drops the stressed-terms sentence rather than leaving a hole when the terms are absent', () => {
    state.status = status({ meta: { null_seeds: 20 } })
    renderOpen()
    expect(section().textContent).toContain('Top 10 as ranked at base costs, not re-ranked.')
    expect(section().textContent).not.toContain('Stressed at')
  })

  it('prints the strategy line and the largest rotation as numbers, since the strip only draws them', () => {
    renderOpen()
    expect(section().textContent).toContain('Strategy\'s largest gap, the line+14.0 pts')
    expect(section().textContent).toContain('Largest of the rotations+16.0 pts')
  })

  it('keeps anti-A out of the label, on a line of its own', () => {
    renderOpen()
    expect(section().textContent).toContain('Anti-A\'s largest gap, a sign check outside the label')
    expect(section().textContent).toContain('+20.0 pts')
  })

  it('gives every Top-10 row its stressed gap, rotation range, anti-A gap and t, under the terms used', () => {
    renderOpen()
    expect(section().textContent).toContain('2 ticks of slippage, commission +$0.50 per round turn')
    const table = section().querySelector('table[aria-label^="Top 10 as ranked"]')
    expect(table?.querySelectorAll('tbody tr')).toHaveLength(2)
    const first = table?.querySelector('tbody tr')?.textContent ?? ''
    expect(first).toContain('+14.0 pts')
    expect(first).toContain('+2.0 pts')
    expect(first).toContain('−2.0 to +6.0')
    expect(first).toContain('−3.0 pts')
    expect(first).toContain('1.50')
  })

  it('reports max-T with what it excluded, and treats an undefined seed as nothing', () => {
    renderOpen()
    const text = section().textContent ?? ''
    expect(text).toContain('Strategy\'s largest t3.25')
    expect(text).toContain('Largest of the seeds\' largest t4.50')
    expect(text).toContain('Strategy\'s rank2 of 4')
    expect(text).toContain('Configs with no seed spread, excluded3')
  })

  it('leads the gross-R table with the per-signal numbers and no decision', () => {
    renderOpen()
    const text = section().textContent ?? ''
    expect(text).toContain('with no decision attached')
    expect(text).toContain('Per signal, primary')
    const gross = section().querySelector('table[aria-label^="Per signal, primary"]')
    expect(gross?.querySelectorAll('tbody tr')).toHaveLength(2)
    expect(gross?.textContent).toContain('5,282')
    expect(gross?.textContent).toContain('−0.016')
  })

  it('keeps per-taken-trade and the other block lengths one step away, with the count they used', () => {
    renderOpen()
    const trade = section().querySelector('details table[aria-label^="Per taken trade"]')
    expect(trade?.textContent).toContain('1,700')
    expect(trade?.textContent).toContain('L = 60')
  })
})

describe('billing and cost per pass', () => {
  it('appear nowhere, closed or open', () => {
    render()
    for (const phase of ['closed', 'open']) {
      const words = (host.textContent ?? '').toLowerCase()
      for (const hidden of ['billing', 'cost per pass', 'price per', 'activation fee', 'periods per pass']) {
        expect(words, `${phase}: ${hidden}`).not.toContain(hidden)
      }
      expect(q('periods-per-pass')).toBeNull()
      expect(q('cost-per-pass')).toBeNull()
      expect(host.querySelector('input')).toBeNull()
      if (phase === 'closed') openDetails()
    }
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
