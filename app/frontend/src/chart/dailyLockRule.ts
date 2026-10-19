// R1: the daily loss lock, enforced by the sim broker (FXR_V2_SPEC.md section 8).
//
// Once the account's equity -- judged at each 1m bar's WORST point, every open position at its adverse
// extreme, summed -- is down by the daily loss limit from the trading day's starting balance, the
// broker flattens every open position, cancels every working order, and takes no new entry until the
// next trading day (18:00 ET). This is the browser twin of the engine's convention-2 daily lock
// (propbt/engine/stepper.py + prop_rules.py): `tests/fixtures/daily_lock_vectors.json` is read by both
// test suites so the two cannot drift. The server's PropRulesTracker stays the verdict; it also
// cross-checks a save (bt_session_service._check_lock_flat).
//
// Pure and framework-free, like holdingRestrictions.ts. No look-ahead: a bar is judged from its own
// OHLC and what happened before it.
import { etClock, addDaysIso } from '../timeFormat'

export interface DailyLockRule {
  // The daily loss limit, USD (positive).
  limit: number
  // The account's realized balance when the step begins (everything closed so far, the bot's too).
  balance: number
  // The balance the trading day of `dayKey` began with.
  dayStartBalance: number
  // The trading day (see tradingDayKey) the two numbers above belong to.
  dayKey: string
  // The account is already locked on that trading day.
  locked: boolean
  // Open P&L held outside the browser's books (a bot's position), counted as the server last marked it.
  externalFloat: number
}

// The CME trading day a time falls in: 18:00 ET -> 17:00 ET next day, named by the day it ENDS on
// (so Sunday 18:00 ET and Monday 09:30 ET are the same day). Same arithmetic as the engine's tagger.
export function tradingDayKey(unixSeconds: number): string {
  const c = etClock(unixSeconds)
  return c.minutes >= 18 * 60 ? addDaysIso(c.date, 1) : c.date
}

// The price at which one position's float made the account's equity equal `thresholdEquity`, given the
// account's realized `balance` -- or null when it is not defined (another position / outside float).
// `openedBeforeBar`: if the position was already open when the bar began and the bar opened beyond the
// level, the crossing happened at the open (a real liquidation is never better than the open).
export function crossingPrice(args: {
  sign: 1 | -1
  entryPrice: number
  contracts: number
  pointValue: number
  balance: number
  thresholdEquity: number
  barOpen: number
  openedBeforeBar: boolean
}): number {
  const { sign, entryPrice, contracts, pointValue, balance, thresholdEquity, barOpen, openedBeforeBar } = args
  let level = entryPrice + (thresholdEquity - balance) / (sign * pointValue * contracts)
  if (openedBeforeBar) level = sign === 1 ? Math.min(level, barOpen) : Math.max(level, barOpen)
  return level
}

// The forced-flatten fill: the WORSE of the bar's close and the crossing level (a long's lower, a
// short's higher), so it is never more favourable than a real liquidation (R1, Q2).
export function worseOfClose(sign: 1 | -1, close: number, crossing: number): number {
  return sign === 1 ? Math.min(close, crossing) : Math.max(close, crossing)
}
