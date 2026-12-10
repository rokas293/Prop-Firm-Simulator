// Data version 2 (#47): nothing is carried across a contract switch. Twin of tests/test_roll_close.py.
import { describe, expect, it } from 'vitest'
import type { Bar } from '../api/types'
import { exitTypeLabel, nextSwitchAfter, type RollSwitch } from './rollRule'
import { advanceReplay, CONTRACT_SPECS, type OpenPosition, type WorkingOrder } from './simBroker'

const SPEC = CONTRACT_SPECS.MNQ
const CLOSE = 1_742_245_200 // 2025-03-17 21:00 UTC: the old contract's last session ends
const OPEN = CLOSE + 3600 // the new contract opens
const SWITCHES: RollSwitch[] = [{ close_time: CLOSE, open_time: OPEN, from_contract: 'MNQH5', to_contract: 'MNQM5' }]

const bar = (time: number, price: number): Bar => ({ time, open: price, high: price, low: price, close: price, volume: 1 })

// `last` minutes before the close, then three bars on the new contract at a different price.
function feed(oldMinutesShort = 0, newPrice = 20300): Bar[] {
  const old = Array.from({ length: 10 - oldMinutesShort }, (_, i) => bar(CLOSE - 600 + i * 60, 20000 + i))
  return [...old, bar(OPEN, newPrice), bar(OPEN + 60, newPrice), bar(OPEN + 120, newPrice)]
}

const long = (bars: Bar[]): OpenPosition => ({
  side: 'long', contracts: 1, entryPrice: bars[0].close, entryTime: bars[0].time, entryIndex: 0, riskUsd: null,
  slPrice: null, tpPrice: null, autoBreakeven: false, trailingPoints: null, tradeKey: 'k', initialContracts: 1,
  ghostSl: null, ghostTp: null,
})

const buyLimit = (bars: Bar[], price: number): WorkingOrder => ({
  id: 'o1', side: 'long', orderType: 'limit', price, contracts: 1, slPrice: null, tpPrice: null, riskUsd: null,
  placedTime: bars[0].time, placedIndex: 0, autoBreakeven: false, trailingPoints: null,
})

const run = (bars: Bar[], to: number, pos: OpenPosition | null, orders: WorkingOrder[] = [], rolls = SWITCHES) =>
  advanceReplay(bars, 0, to, pos, orders, SPEC, 0, null, null, rolls)

describe('advanceReplay across a contract switch', () => {
  it('closes at the close of the last bar on the old contract, and not before', () => {
    const bars = feed()
    expect(run(bars, 8, long(bars)).position).not.toBeNull()
    const r = run(bars, 12, long(bars))
    expect(r.position).toBeNull()
    expect(r.closedForRoll).toBe(true)
    expect(r.closedTrades).toHaveLength(1)
    expect(r.closedTrades[0]).toMatchObject({ exitType: 'closed_for_roll', exitTime: bars[9].time, exitPrice: 20009 })
  })

  it('gives the same trade stepped bar by bar', () => {
    const bars = feed()
    let pos: OpenPosition | null = long(bars)
    const closed = []
    for (let i = 0; i < bars.length - 1; i++) {
      const r = advanceReplay(bars, i, i + 1, pos, [], SPEC, 0, null, null, SWITCHES)
      pos = r.position
      closed.push(...r.closedTrades)
    }
    expect(closed).toEqual(run(bars, bars.length - 1, long(bars)).closedTrades)
  })

  it('uses the old contract last price when its bars stop short of the close', () => {
    const bars = feed(4)
    const r = run(bars, bars.length - 1, long(bars))
    expect(r.closedTrades[0]).toMatchObject({ exitType: 'closed_for_roll', exitTime: bars[5].time, exitPrice: 20005 })
  })

  it('cancels a working order, so it cannot fill on the new contract', () => {
    const bars = feed(0, 19000) // the new contract trades under the limit
    const r = run(bars, bars.length - 1, null, [buyLimit(bars, 19500)])
    expect(r.filledOrderIds).toEqual([])
    expect(r.workingOrders).toEqual([])
    expect(r.closedForRoll).toBe(true)
  })

  it('does nothing without switches (data version 1)', () => {
    const bars = feed()
    const r = run(bars, bars.length - 1, long(bars), [], [])
    expect(r.position).not.toBeNull()
    expect(r.closedForRoll).toBe(false)
  })
})

describe('roll helpers', () => {
  it('names the next switch until the new contract has opened', () => {
    expect(nextSwitchAfter(SWITCHES, CLOSE)).toBe(SWITCHES[0])
    expect(nextSwitchAfter(SWITCHES, OPEN)).toBeNull()
  })

  it('reads the exit type in words and leaves the others as stored', () => {
    expect(exitTypeLabel('closed_for_roll')).toBe('closed for roll')
    expect(exitTypeLabel('stop_loss')).toBe('stop_loss')
  })
})
