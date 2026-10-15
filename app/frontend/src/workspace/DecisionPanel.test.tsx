// G10b: the decision panel shows the engine's record as it is and links the journaled trade.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DecisionRecord } from '../api/types'
import DecisionPanel from './DecisionPanel'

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

const ENTRY: DecisionRecord = {
  id: 'continuation:1678150920:0',
  kind: 'entry',
  leg: 'continuation',
  session: 'asia',
  trading_day: '2023-03-07',
  time: 1678150920,
  code: 'continuation_entry',
  label: 'Asia open · spike down 6.25 pt · continuation short · SL 10 pt / TP 1.5R',
  short: 'short · continuation',
  inputs: [
    { key: 'fair_value', label: 'Fair value', value: 12330.75, unit: 'price', used: true },
    { key: 'spike_size', label: 'Spike (close vs fair value)', value: -6.25, unit: 'pt', used: true },
    { key: 'atr_14', label: 'ATR (14)', value: 2.73, unit: 'pt', used: false },
  ],
  levels: [{ key: 'fair_value', label: 'Fair value', price: 12330.75, role: 'fair_value' }],
  order: { side: 'short', contracts: 1, sl_points: 10, tp_points: 15, rr: 1.5 },
  execution: { status: 'filled', time: 1678150980, price: 12324, sl_price: 12334, tp_price: 12309, contracts: 1 },
  exit: null,
  trade_key: 'bot:1678150980',
  trade_id: 7,
}

function render(record: DecisionRecord, over: Partial<Parameters<typeof DecisionPanel>[0]> = {}) {
  const onClose = vi.fn()
  const onOpenTrade = vi.fn()
  act(() => root.render(<DecisionPanel record={record} instrument="MNQ" onClose={onClose} onOpenTrade={onOpenTrade} {...over} />))
  return { onClose, onOpenTrade }
}

describe('DecisionPanel', () => {
  it('shows the label, what it saw (and context apart), and the levels with SL / TP once filled', () => {
    render(ENTRY)
    const text = host.textContent ?? ''
    expect(text).toContain('Asia open · spike down 6.25 pt · continuation short')
    expect(text).toContain('Filled at 12,324.00 on the next bar’s open')
    expect(text).toContain('12,330.75')
    expect(text).toContain('-6.25 pt')
    expect(text).toContain('Context, not read by the rule')
    expect(text).toContain('Stop loss')
    expect(text).toContain('12,334.00')
    expect(text).toContain('12,309.00')
  })

  it('opens the journaled trade', () => {
    const { onOpenTrade } = render(ENTRY)
    const btn = [...host.querySelectorAll('button')].find((b) => b.textContent?.includes('Open the trade in the journal'))
    expect(btn).toBeTruthy()
    act(() => btn!.click())
    expect(onOpenTrade).toHaveBeenCalledWith(7)
  })

  it('says the trade is still open until it closes, and offers no link', () => {
    render({ ...ENTRY, trade_id: null })
    expect(host.textContent).toContain('reaches the journal when it closes')
    expect([...host.querySelectorAll('button')].some((b) => b.textContent?.includes('journal'))).toBe(false)
  })

  it('a skip has its reasons and no trade', () => {
    render({
      ...ENTRY,
      id: 'mean_reversion:1:0',
      kind: 'skip',
      leg: 'mean_reversion',
      code: 'no_consolidation',
      label: 'Asia · break up of 12,344.00 · not consolidated (range 9.50 > 8 pt) · skipped',
      order: null,
      execution: null,
      trade_key: null,
      trade_id: null,
      levels: [{ key: 'break', label: 'Level broken', price: 12344, role: 'bos' }],
    })
    expect(host.textContent).toContain('not consolidated (range 9.50 > 8 pt)')
    expect(host.textContent).toContain('Level broken')
    expect(host.textContent).not.toContain('journal')
  })

  it('an exit shows what closed and the engine’s numbers', () => {
    render({
      ...ENTRY,
      id: 'exit:1678151700:0',
      kind: 'exit',
      code: 'stop_loss',
      label: 'Stop loss · -10.25 pt',
      inputs: [],
      order: null,
      execution: null,
      exit: { entry_id: ENTRY.id, exit_type: 'stop_loss', entry_price: 12324, exit_price: 12334.25, points: -10.25, pnl_usd: -21.8 },
    })
    const text = host.textContent ?? ''
    expect(text).toContain('Stop loss')
    expect(text).toContain('-10.25 pt')
    expect(text).toContain('-$21.80')
  })

  it('closes on its button and on Escape without letting the key through', () => {
    const { onClose } = render(ENTRY)
    act(() => (host.querySelector('button[aria-label="Close decision"]') as HTMLButtonElement).click())
    expect(onClose).toHaveBeenCalledTimes(1)
    const reached = vi.fn()
    window.addEventListener('keydown', reached)
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    window.removeEventListener('keydown', reached)
    expect(onClose).toHaveBeenCalledTimes(2)
    expect(reached).not.toHaveBeenCalled()
  })
})
