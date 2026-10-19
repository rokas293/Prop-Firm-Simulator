import { describe, expect, it } from 'vitest'
import { DAILY_LOCK_BLOCK, buildDailyLockRule, dailyLockRefusal, manualEntriesLocked } from './dailyLock'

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

describe('buildDailyLockRule (R1)', () => {
  const status = { status: 'incomplete', daily_locked: false, day_start_balance: 50120, daily_loss: { limit: 1000 } }

  it('takes the server numbers and names the trading day of the step start', () => {
    const rule = buildDailyLockRule(status, 50200, Date.parse('2025-01-06T15:00:00Z') / 1000, -35)
    expect(rule).toEqual({
      limit: 1000, balance: 50200, dayStartBalance: 50120, dayKey: '2025-01-06', locked: false, externalFloat: -35,
    })
  })

  it('is null with nothing to enforce: no rules, no daily limit, a Combine that has ended', () => {
    const t = Date.parse('2025-01-06T15:00:00Z') / 1000
    expect(buildDailyLockRule(null, 50000, t, 0)).toBeNull()
    expect(buildDailyLockRule({ ...status, daily_loss: { limit: null } }, 50000, t, 0)).toBeNull()
    expect(buildDailyLockRule({ ...status, status: 'failed' }, 50000, t, 0)).toBeNull()
  })

  it('carries an already-locked day through', () => {
    const t = Date.parse('2025-01-06T15:00:00Z') / 1000
    expect(buildDailyLockRule({ ...status, daily_locked: true }, 49000, t, 0)?.locked).toBe(true)
  })
})
