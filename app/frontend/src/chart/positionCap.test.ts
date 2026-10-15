import { describe, expect, it } from 'vitest'
import { manualCap, positionCapMessage } from './positionCap'

describe('positionCapMessage', () => {
  it('allows anything up to and including the cap', () => {
    expect(positionCapMessage(5, 5, 'Order')).toBeNull()
    expect(positionCapMessage(1, 5, 'Order')).toBeNull()
  })

  it('rejects the first contract over the cap with a message naming the size and the limit', () => {
    const msg = positionCapMessage(6, 5, 'Market order')
    expect(msg).toContain('Market order of 6 contracts')
    expect(msg).toContain('5-contract position limit')
  })

  it('never caps an account with no limit (practice session, or a missing field)', () => {
    expect(positionCapMessage(50, null, 'Order')).toBeNull()
    expect(positionCapMessage(50, undefined, 'Order')).toBeNull()
  })
})

describe('manualCap (FXR_V2_SPEC.md section 8, G10c)', () => {
  it('is the account cap less what Autopilot reserves, never below zero, and null when uncapped', () => {
    expect(manualCap(5, 0)).toBe(5)
    expect(manualCap(5, 1)).toBe(4)
    expect(manualCap(5, undefined)).toBe(5)
    expect(manualCap(2, 3)).toBe(0)
    expect(manualCap(null, 2)).toBeNull()
  })

  it('a refusal under a reservation says what is held back', () => {
    const msg = positionCapMessage(5, manualCap(5, 1), 'Market order', 0, '', 1)
    expect(msg).toBe(
      "Market order of 5 contracts is over your 4-contract limit. Autopilot reserves 1 of the account's 5 contracts for the bot. Reduce the size and try again.",
    )
    // the same frame when another instrument already holds some of the room
    expect(positionCapMessage(3, manualCap(5, 1), 'Order', 2, 'MES', 1)).toBe(
      "Order of 3 would make 5 open is over your 4-contract limit. Autopilot reserves 1 of the account's 5 contracts for the bot. Reduce the size and try again.",
    )
    expect(positionCapMessage(4, manualCap(5, 1), 'Market order', 0, '', 1)).toBeNull()
  })
})
