// What a result says first and how it colours it: the gap card, the caveat line and the empty canvas.
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { EvalLabConfigDetail } from '../api/types'
import LabEmpty from './LabEmpty'
import SummaryCards from './SummaryCards'
import { CaveatBar } from './ui'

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
const render = (node: ReactNode) => act(() => root.render(node))

const DETAIL = {
  pass_rate: 0.276, pass_rate_ci: [0.2, 0.3], null_pass_rate: 0.167, null_seed_range: [0, 0.448], gap: 0.109,
  gap_ci: { L60: [0.109, 0.109] }, evidence: false, to_pass: { median_days: 3, p90_days: 4.6 }, null_to_pass: { median_days: 5 },
} as unknown as EvalLabConfigDetail
const gapValue = () => [...host.querySelectorAll('div')].find((e) => e.textContent === '+10.9 pts' && e.children.length === 0)!

describe('the gap card', () => {
  // A positive gap whose interval excludes zero still is not green while some random seed did as well.
  it('is not green while the config does not meet the evidence rule', () => {
    render(<SummaryCards detail={DETAIL} seeds={20} loading={false} />)
    expect(host.textContent).toContain('does not meet the evidence rule')
    expect(gapValue().className).toContain('text-text')
    expect(host.innerHTML).not.toContain('positive')
  })

  it('is green once the rule is met', () => {
    render(<SummaryCards detail={{ ...DETAIL, evidence: true }} seeds={20} loading={false} />)
    expect(gapValue().className).toContain('text-positive-fg')
  })
})

describe('CaveatBar', () => {
  it('shows one line, with the full text on hover and behind Details', () => {
    render(<CaveatBar short="Short line." full="The full sentences." />)
    const line = host.querySelector('p')!
    expect(line.textContent).toBe('Short line.')
    expect(line.getAttribute('title')).toBe('The full sentences.')
    const button = host.querySelector('button')!
    const full = document.getElementById(button.getAttribute('aria-controls')!)!
    expect(full.hidden).toBe(true)
    act(() => button.click())
    expect(full.hidden).toBe(false)
    expect(button.getAttribute('aria-expanded')).toBe('true')
  })
})

describe('the empty canvas', () => {
  it('shows the rules, why it died and what a run produces', () => {
    render(
      <LabEmpty
        strategyName="A1 · NY opening-range breakout" symbol="MES" dataVersion={2}
        idea={{ id: 'a1', name: 'A1', rules: 'Range is 09:30 to 09:45.', stage: 'pine_screen', status: 'killed', kill_reason: 'Profit factor too low.', strategies: ['a1'], log: null, results: [] }}
      />,
    )
    for (const words of ['Not evaluated yet', 'Range is 09:30 to 09:45.', 'Profit factor too low.', 'What a run produces', 'Verdict']) {
      expect(host.textContent).toContain(words)
    }
  })
})
