// FXR_V2_SPEC.md section 6 / G10c: once a prop session's daily loss limit is reached, no NEW
// entry (Buy, Sell, Place Order, a right-click order) until the next trading day; exits stay
// allowed. The verdict is the server's (PropRulesTracker): this only reads it, and the server
// refuses the save too. Pure and framework-free, like holdingRestrictions.ts.
import { tradingDayKey, type DailyLockRule } from './dailyLockRule'

export const DAILY_LOCK_BLOCK = 'Daily loss limit reached: no new trades until the next trading day'

interface LockSource {
  daily_locked: boolean
  status: string
}

// `prop`: the Prop Rules status (status 'incomplete' = the Combine is still open, so a lock
// means something; a failed/passed account has its own outcome screen). `autopilot`: the run's
// account-level lock, which is the same lock seen from the bot's tracker.
export function manualEntriesLocked(prop: LockSource | null | undefined, autopilot: LockSource | null | undefined): boolean {
  if (prop && prop.daily_locked && prop.status === 'incomplete') return true
  if (autopilot && autopilot.daily_locked && (autopilot.status === 'running' || autopilot.status === 'off')) return true
  return false
}

export function dailyLockRefusal(locked: boolean): string | null {
  return locked ? DAILY_LOCK_BLOCK : null
}

// R1: the rule the sim broker enforces while it steps (flatten + cancel + no entries until the next
// trading day). Built from the server's Prop Rules reading, which owns the numbers: the realized
// balance, the day's starting balance and the limit. null = nothing to enforce (no prop rules, no
// daily limit, or a Combine that is no longer open).
export interface LockInputs {
  status: string
  daily_locked: boolean
  day_start_balance: number
  daily_loss: { limit: number | null }
}

export function buildDailyLockRule(
  status: LockInputs | null | undefined,
  balance: number | null | undefined,
  fromTime: number,
  botFloat: number,
): DailyLockRule | null {
  if (!status || status.status !== 'incomplete') return null
  const limit = status.daily_loss.limit
  if (limit === null || limit === undefined || balance === null || balance === undefined) return null
  return {
    limit,
    balance,
    dayStartBalance: status.day_start_balance,
    dayKey: tradingDayKey(fromTime),
    locked: status.daily_locked,
    externalFloat: botFloat,
  }
}

export const DAILY_LOCK_FLATTENED = 'Daily loss limit reached: positions flattened and orders cancelled. No new trades until the next trading day.'
