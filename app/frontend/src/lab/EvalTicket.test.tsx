// The ticket sends the API a spec and shows the API's answers: the config count, the reason it cannot run, the progress.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EvalLabJob, EvalLabPreview, EvalLabStrategy } from '../api/types'
import EvalTicket from './EvalTicket'
import { defaultTicket } from './views'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const A1: EvalLabStrategy = { id: 'a1', name: 'NY opening-range breakout', code: 'A1', kind: 'native', sizing: 'risk', dimensions: ['target_r'], params: {} }
const PREVIEW: EvalLabPreview = { job_id: 'j', n_configs: 18, cached: false, status: null, needs_parity: false, reason: null, parity_command: null, spec: {} }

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

function render(over: Partial<Parameters<typeof EvalTicket>[0]> = {}) {
  const onChange = vi.fn()
  const onRun = vi.fn()
  const onCancel = vi.fn()
  const props = {
    strategy: A1, symbol: 'MNQ', dataVersion: 2, ticket: defaultTicket(A1), preview: PREVIEW, previewError: null,
    job: undefined as EvalLabJob | undefined, starting: false, startError: null, ...over, onChange, onRun, onCancel,
  }
  act(() => root.render(<EvalTicket {...props} />))
  return { onChange, onRun, onCancel }
}
const runButton = () => [...host.querySelectorAll('button')].find((b) => /Run evaluation|Running|Starting/.test(b.textContent ?? ''))!
const pill = (text: string) => [...host.querySelectorAll('button')].find((b) => b.textContent === text)!

describe('EvalTicket', () => {
  it('names the strategy, never its id', () => {
    render()
    expect(host.textContent).toContain('NY opening-range breakout A1 on the Topstep $50K Combine')
  })

  it('fills a selected pill and leaves the others quiet', () => {
    render()
    expect(pill('$250').className).toContain('bg-[var(--lab-run)]')
    expect(pill('$100').className).not.toMatch(/(^| )bg-/)
  })

  it('keeps the disabled Run button readable and points it at the reason', () => {
    render({ preview: { ...PREVIEW, needs_parity: true, reason: 'Parity comes first.' } })
    const button = runButton()
    expect(button.className).not.toContain('opacity')
    expect(document.getElementById(button.getAttribute('aria-describedby')!)!.textContent).toContain('Parity comes first.')
  })

  it('shows only the pills the strategy has, with the config count from the API', () => {
    render()
    expect(host.textContent).toContain('Risk per trade')
    expect(host.textContent).toContain('Target')
    expect(host.textContent).not.toContain('Trades a day')
    expect(host.textContent).toContain('18 configs')
    expect(runButton().disabled).toBe(false)
  })

  it('hands a toggled pill back to the page as a new ticket', () => {
    const props = render()
    expect(pill('$250').getAttribute('aria-pressed')).toBe('true')
    act(() => pill('$250').click())
    expect(props.onChange).toHaveBeenCalledTimes(1)
    expect(props.onChange.mock.calls[0][0].sizes).toEqual([500, 1000])
  })

  it('runs only on a click of the green button', () => {
    const props = render()
    act(() => runButton().click())
    expect(props.onRun).toHaveBeenCalledTimes(1)
  })

  it('refuses in words, and does not run, when parity has not been done', () => {
    const props = render({ preview: { ...PREVIEW, needs_parity: true, reason: 'This strategy has not had its parity check on this data and code yet.', parity_command: 'python -m propbt.eval_lab parity spec.json' } })
    expect(runButton().disabled).toBe(true)
    expect(host.textContent).toContain('has not had its parity check')
    expect(host.textContent).toContain('python -m propbt.eval_lab parity spec.json')
    act(() => runButton().click())
    expect(props.onRun).not.toHaveBeenCalled()
  })

  it('disables Run, with the reason, when the ticket itself is incomplete', () => {
    render({ ticket: { ...defaultTicket(A1), sizes: [] } })
    expect(runButton().disabled).toBe(true)
    expect(host.textContent).toContain('Pick at least one risk per trade.')
  })

  it('shows the live progress of a running job and lets it be cancelled', () => {
    const job: EvalLabJob = { id: 'j', status: 'running', stage: 'simulate', done: 6, total: 18, eta_seconds: 60, spec: {}, started_utc: '', finished_utc: null, heartbeat_utc: '', message: null, error: null, has_results: false }
    const props = render({ job })
    expect(runButton().disabled).toBe(true)
    expect(runButton().textContent).toBe('Running…')
    const bar = host.querySelector('[role="progressbar"]')!
    expect(bar.getAttribute('aria-valuenow')).toBe('33')
    expect(host.textContent).toContain('6 of 18')
    act(() => [...host.querySelectorAll('button')].find((b) => b.textContent === 'Cancel')!.click())
    expect(props.onCancel).toHaveBeenCalled()
  })
})
