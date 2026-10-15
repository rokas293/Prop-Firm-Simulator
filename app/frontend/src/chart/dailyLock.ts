// FXR_V2_SPEC.md section 6 / G10c: once a prop session's daily loss limit is reached, no NEW
// entry (Buy, Sell, Place Order, a right-click order) until the next trading day; exits stay
// allowed. The verdict is the server's (PropRulesTracker): this only reads it, and the server
// refuses the save too. Pure and framework-free, like holdingRestrictions.ts.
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
