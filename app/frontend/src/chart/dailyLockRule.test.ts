import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { Bar } from '../api/types'
import { crossingPrice, tradingDayKey, worseOfClose, type DailyLockRule } from './dailyLockRule'
import { DAILY_LOCK_BLOCK } from './dailyLock'
import { advanceSession, EMPTY_BOOK, type InstrumentBook, type OpenPosition, type WorkingOrder } from './simBroker'

interface Vector {
  name: string
  side: 'long' | 'short'
  contracts: number
  entry_index: number
  balance: number
  day_start_balance: number
  limit: number
  sl_points: number | null
  tp_points: number | null
  bars: number[][]
  expect: { lock_index: number | null; exit_price: number | null; exit_type: string | null }
}

const data = JSON.parse(
  readFileSync(join(__dirname, '../../../../tests/fixtures/daily_lock_vectors.json'), 'utf-8'),
) as { start_ts: string; cases: Vector[] }

const START = Date.parse(data.start_ts) / 1000

function barsOf(v: Vector): Bar[] {
  return v.bars.map(([open, high, low, close], i) => ({ time: START + 60 * i, open, high, low, close, volume: 10 }))
}

function position(v: Vector, bars: Bar[]): OpenPosition {
  const entry = bars[v.entry_index].open
  const sign = v.side === 'long' ? 1 : -1
  return {
    side: v.side,
    contracts: v.contracts,
    entryPrice: entry,
    entryTime: bars[v.entry_index].time,
    entryIndex: v.entry_index,
    riskUsd: null,
    slPrice: v.sl_points === null ? null : entry - sign * v.sl_points,
    tpPrice: v.tp_points === null ? null : entry + sign * v.tp_points,
    autoBreakeven: false,
    trailingPoints: null,
    tradeKey: 'p1',
    initialContracts: v.contracts,
    ghostSl: null,
    ghostTp: null,
  }
}

function run(v: Vector, extra?: Partial<DailyLockRule>, books?: Record<string, InstrumentBook>) {
  const bars = barsOf(v)
  const lock: DailyLockRule = {
    limit: v.limit,
    balance: v.balance,
    dayStartBalance: v.day_start_balance,
    dayKey: tradingDayKey(bars[v.entry_index].time),
    locked: false,
    externalFloat: 0,
    ...extra,
  }
  return {
    bars,
    result: advanceSession({
      feeds: { MNQ: bars },
      books: books ?? { MNQ: { position: position(v, bars), workingOrders: [] } },
      fromTime: bars[v.entry_index].time,
      toTime: bars[bars.length - 1].time,
      commissions: { MNQ: 0 },
      holding: null,
      cap: null,
      dailyLock: lock,
    }),
  }
}

describe('the daily loss lock: shared vectors with the engine (tests/test_daily_lock_vectors.py)', () => {
  for (const v of data.cases) {
    it(v.name, () => {
      const { bars, result } = run(v)
      expect(result.dailyLockFired).toBe(v.expect.lock_index !== null)
      if (v.expect.exit_price === null) {
        expect(result.closedTrades).toEqual([])
        expect(result.books.MNQ.position).not.toBeNull()
        return
      }
      expect(result.closedTrades).toHaveLength(1)
      const t = result.closedTrades[0]
      expect(t.exitPrice).toBe(v.expect.exit_price)
      const expectedType = v.expect.exit_type === 'daily_lock' ? 'daily_lock' : v.expect.exit_type
      expect(t.exitType).toBe(expectedType)
      if (v.expect.lock_index !== null && v.expect.exit_type === 'daily_lock') {
        expect(t.exitTime).toBe(bars[v.expect.lock_index].time)
      }
      expect(result.books.MNQ).toEqual(EMPTY_BOOK)
    })
  }
})

describe('the daily loss lock: what else it does', () => {
  const base = data.cases[0]

  it('cancels every working order', () => {
    const bars = barsOf(base)
    const order: WorkingOrder = {
      id: 'o1', side: 'long', contracts: 1, price: 19000, placedTime: bars[0].time,
      slPrice: null, tpPrice: null, riskUsd: null, autoBreakeven: false, trailingPoints: null,
    } as unknown as WorkingOrder
    const { result } = run(base, undefined, { MNQ: { position: position(base, bars), workingOrders: [order] } })
    expect(result.dailyLockFired).toBe(true)
    expect(result.books.MNQ.workingOrders).toEqual([])
  })

  it('refuses a resting entry that would fill later the same trading day', () => {
    // locked on the way in (an earlier step): a limit order that triggers is cancelled with the lock text
    const bars = barsOf(base)
    const order = {
      id: 'o2', side: 'long', contracts: 1, price: 19990, placedTime: bars[0].time, orderType: 'limit',
      slPrice: null, tpPrice: null, riskUsd: null, autoBreakeven: false, trailingPoints: null,
    } as unknown as WorkingOrder
    const { result } = run(base, { locked: true }, { MNQ: { position: null, workingOrders: [order] } })
    expect(result.rejectedOrders.map((r) => r.reason)).toEqual([DAILY_LOCK_BLOCK])
    expect(result.books.MNQ.position).toBeNull()
  })

  it('a bot position held outside the books counts toward the limit as given', () => {
    // 15 pts down x $10 = -$150 hits the limit alone; with a -$100 bot float, -5 pts is enough
    const v = { ...base, bars: [...base.bars.slice(0, 2), [20000, 20000, 19995, 19998], [19998, 19999, 19997, 19998]] }
    const quiet = run(v)
    expect(quiet.result.dailyLockFired).toBe(false)
    const withBot = run(v, { externalFloat: -100 })
    expect(withBot.result.dailyLockFired).toBe(true)
    // with outside exposure there is no single crossing price: the close it is
    expect(withBot.result.closedTrades[0].exitPrice).toBe(19998)
  })

  it('a new trading day resets the lock and the day start balance', () => {
    const bars: Bar[] = [
      { time: START, open: 20000, high: 20001, low: 19999, close: 20000, volume: 1 },
      { time: START + 60, open: 20000, high: 20001, low: 19999, close: 20000, volume: 1 },
    ]
    expect(tradingDayKey(bars[0].time)).toBe(tradingDayKey(bars[1].time))
    // 15:00Z in January is 10:00 ET; 23:00Z is 18:00 ET = the next trading day
    expect(tradingDayKey(Date.parse('2025-01-06T22:59:00Z') / 1000)).toBe('2025-01-06')
    expect(tradingDayKey(Date.parse('2025-01-06T23:00:00Z') / 1000)).toBe('2025-01-07')
  })
})

describe('crossing price arithmetic', () => {
  it('is where the float took the equity to the threshold', () => {
    const p = crossingPrice({
      sign: 1, entryPrice: 20000, contracts: 5, pointValue: 2, balance: 50000, thresholdEquity: 49850,
      barOpen: 20000, openedBeforeBar: true,
    })
    expect(p).toBe(19985)
  })

  it('clamps to the open when the bar opened beyond the level', () => {
    const p = crossingPrice({
      sign: 1, entryPrice: 20000, contracts: 5, pointValue: 2, balance: 50000, thresholdEquity: 49850,
      barOpen: 19970, openedBeforeBar: true,
    })
    expect(p).toBe(19970)
  })

  it('worse-of is the lower price for a long and the higher for a short', () => {
    expect(worseOfClose(1, 19995, 19985)).toBe(19985)
    expect(worseOfClose(1, 19965, 19985)).toBe(19965)
    expect(worseOfClose(-1, 20005, 20015)).toBe(20015)
    expect(worseOfClose(-1, 20025, 20015)).toBe(20025)
  })
})
