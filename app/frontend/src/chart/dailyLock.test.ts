import { describe, expect, it } from 'vitest'
import { DAILY_LOCK_BLOCK, dailyLockRefusal, manualEntriesLocked } from './dailyLock'

describe('manualEntriesLocked (G10c)', () => {
  it('is locked while the Combine is open and the daily limit is reached', () => {
    expect(manualEntriesLocked({ daily_locked: true, status: 'incomplete' }, null)).toBe(true)
  })
  it('is open when the limit is not reached, or there is no prop status yet', () => {
    expect(manualEntriesLocked({ daily_locked: false, status: 'incomplete' }, null)).toBe(false)
    expect(manualEntriesLocked(undefined, undefined)).toBe(false)
  })
  it('a failed or passed account is not "locked": its outcome screen owns that', () => {
    expect(manualEntriesLocked({ daily_locked: true, status: 'failed' }, null)).toBe(false)
    expect(manualEntriesLocked({ daily_locked: true, status: 'passed' }, null)).toBe(false)
  })
  it("the bot's account-level lock counts while its run is on or off, not once it ended", () => {
    expect(manualEntriesLocked(null, { daily_locked: true, status: 'running' })).toBe(true)
    expect(manualEntriesLocked(null, { daily_locked: true, status: 'off' })).toBe(true)
    expect(manualEntriesLocked(null, { daily_locked: true, status: 'failed' })).toBe(false)
  })
  it('the tooltip names the reason and when it ends', () => {
    expect(dailyLockRefusal(true)).toBe(DAILY_LOCK_BLOCK)
    expect(DAILY_LOCK_BLOCK).toContain('next trading day')
    expect(dailyLockRefusal(false)).toBeNull()
  })
})
