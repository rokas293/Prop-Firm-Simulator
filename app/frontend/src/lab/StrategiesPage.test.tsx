// An idea card shows the funnel stage, the kill reason and the key numbers, and opens the right strategy and market.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EvalLabIdea, EvalLabIdeaResult, EvalLabStrategy } from '../api/types'
import { Backlog, IdeaCard } from './StrategiesPage'
import { funnelSteps, groupIdeas, isBacklog } from './views'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

const RESULT: EvalLabIdeaResult = {
  job: 'j', strategy: 'a1', symbol: 'MNQ', data_version: 2, created_utc: '2026-12-14T00:00:00+00:00', current: false,
  first_start: '2021-07-19', last_start: '2024-07-22', evidence_count: 0, n_configs: 80,
  verdict: { edge: false, title: 'No edge detected', detail: 'None did.' }, caveat: 'Full caveat.', caveat_short: 'In-sample, best of 80.',
  best: {
    id: 'r500_t1_dllon_c50', risk_usd: 500, contracts: null, target_r: 1, max_trades: null, profit_stop: null, dll_on: true,
    consistency: 0.5, session_arm: null, pass_rate: 0.262, null_pass_rate: 0.209, gap: 0.053, gap_ci: { L60: [-0.092, 0.253] },
    accounts_per_pass: 3.8, duplicate_of: null, duplicates: 4, evidence: false, signals_total: 1, signals_skipped: 0, skipped_share: 0,
  },
}
const IDEA: EvalLabIdea = {
  id: 'a1', name: 'NY opening-range breakout', code: 'A1', rules: 'One breakout a day.', stage: 'pine_screen', status: 'killed',
  kill_reason: 'Profit factor too low.', strategies: ['a1'], log: null, results: [RESULT],
}
const A1: EvalLabStrategy = { id: 'a1', name: IDEA.name, kind: 'native', sizing: 'risk', dimensions: ['target_r'], params: {} }

const render = (idea: EvalLabIdea, strategies: EvalLabStrategy[] = [A1]) => {
  const onOpen = vi.fn()
  act(() => root.render(<IdeaCard idea={idea} strategies={strategies} onOpen={onOpen} />))
  return onOpen
}
const open = () => [...host.querySelectorAll('button')].filter((b) => b.textContent === 'Open in Eval Lab')

describe('IdeaCard', () => {
  it('shows why it died and the key numbers, with the caveat and the config in words', () => {
    render(IDEA)
    for (const words of ['Killed · Pine screen', 'Killed here', 'Profit factor too low.', 'No edge detected',
      '$500 risk · 1R · DLL on · 50% consistency', '26.2%', '20.9%', '+5.3 pts', 'None did.', 'In-sample, best of 80.', 'Full caveat.', 'Older simulator code']) {
      expect(host.textContent).toContain(words)
    }
    expect(host.textContent).not.toContain('r500_t1')
    expect(host.innerHTML).not.toContain('positive')      // the gap does not meet the evidence rule
  })

  it('opens the result it was clicked on', () => {
    const onOpen = render(IDEA)
    act(() => open()[0].click())
    expect(onOpen).toHaveBeenCalledWith({ strategy: 'a1', symbol: 'MNQ', dataVersion: 2 })
  })

  it('opens an import without results on its own market', () => {
    const imported: EvalLabStrategy = { id: 'import_x', name: 'Imported · x.csv', kind: 'trades', sizing: 'contracts', dimensions: [], params: {}, symbol: 'MES', data_version: 1 }
    const onOpen = render({ ...IDEA, stage: null, status: 'unlogged', kill_reason: null, strategies: ['import_x'], results: [] }, [imported])
    expect(host.textContent).toContain('Not logged')
    expect(host.querySelector('ol')).toBeNull()
    act(() => open()[0].click())
    expect(onOpen).toHaveBeenCalledWith({ strategy: 'import_x', symbol: 'MES', dataVersion: 1 })
  })

  it('offers nothing to open for an idea that is not coded yet', () => {
    render({ ...IDEA, stage: 'written', status: 'active', kill_reason: null, strategies: [], results: [] })
    expect(open()).toHaveLength(0)
  })
})

describe('a Pass Lab idea', () => {
  const e2: EvalLabIdea = {
    ...IDEA, id: 'session_open', name: 'Session-open', code: 'E2', stage: 'eval_lab', stage_label: 'Pass Lab (E2)', results: [],
    from_pass_lab: true, strategies: ['a1'],
    pass_lab: [{
      symbol: 'MNQ', data_version: 1, n_configs: 640, first_start: '2021-07-19', last_start: '2024-07-22',
      best: { risk_usd: 500, target_r: 3, max_trades: 1, profit_stop: null, dll_on: true, consistency: 0.5, session_arm: 'first_signal',
        pass_rate: 0.241, null_pass_rate: 0.215, gap: 0.026, gap_ci: { L60: [-0.055, 0.093] }, evidence: false },
      headline: 'No in-sample evidence.', caveat_short: 'Best of 640.', caveat: 'Full.',
    }],
  }

  it('is killed at the Pass Lab and shows E2 numbers beside random entries, tagged with the data version', () => {
    render(e2)
    for (const words of ['Killed · Pass Lab (E2)', 'E2', 'MNQ · data v1', '24.1%', '21.5%', '+2.6 pts', '−5.5 to +9.3 pts', 'Best of 640.',
      '$500 risk · 3R · 1 trade a day · First signal · DLL on · 50% consistency']) {
      expect(host.textContent).toContain(words)
    }
    expect(host.textContent).not.toContain('No saved Eval Lab run')
    expect(host.innerHTML).not.toContain('positive')
  })

  it('says so when the results file is not there, and shows no numbers', () => {
    render({ ...e2, pass_lab: [] })
    expect(host.textContent).toContain('The E2 results file is not on this server')
    expect(host.querySelector('table')).toBeNull()
  })
})

describe('the backlog', () => {
  const waiting: EvalLabIdea = { ...IDEA, id: 'vwap', name: 'VWAP mean reversion', rules: 'Not written down yet.', stage: 'written', status: 'active', kill_reason: null, strategies: [], results: [] }

  it('is listed by name, with the words the ideas share said once', () => {
    expect([isBacklog(waiting), isBacklog(IDEA), isBacklog({ ...waiting, strategies: ['vwap'] })]).toEqual([true, false, false])
    act(() => root.render(<Backlog ideas={[waiting, { ...waiting, id: 'sweep', name: 'Overnight sweep' }]} />))
    expect(host.textContent).toContain('VWAP mean reversion')
    expect(host.textContent).toContain('Overnight sweep')
    expect(host.textContent?.match(/Not written down yet/g)).toHaveLength(1)
    expect(host.querySelector('ol')).toBeNull()
  })

  it('comes last and is not counted as being in the funnel', () => {
    expect(groupIdeas([waiting, IDEA]).map((g) => g.title)).toEqual(['Killed', 'Not tested yet'])
  })
})

describe('the funnel', () => {
  it('marks what was passed, where it is and what is ahead', () => {
    expect(funnelSteps({ stage: 'eval_lab', status: 'active' }).map((s) => s.state)).toEqual(['passed', 'passed', 'current', 'ahead', 'ahead', 'ahead'])
    expect(funnelSteps({ stage: 'pine_screen', status: 'killed' })[1].state).toBe('killed')
    expect(funnelSteps({ stage: null, status: 'unlogged' })).toEqual([])
  })

  it('groups ideas by status and leaves out an empty group', () => {
    expect(groupIdeas([IDEA]).map((g) => g.title)).toEqual(['Killed'])
  })
})
