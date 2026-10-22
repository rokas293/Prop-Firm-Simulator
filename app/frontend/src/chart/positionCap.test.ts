import { describe, expect, it } from 'vitest'
import { accountCapContracts, manualCap, positionCapMessage } from './positionCap'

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

describe('accountCapContracts (R2: the server sends the cap in mini-equivalents)', () => {
  it("turns Topstep's 5 minis into 50 micro contracts", () => {
    expect(accountCapContracts(5, 0.1)).toBe(50)
    expect(accountCapContracts(2.5, 0.1)).toBe(25)
    expect(accountCapContracts(0.3, 0.1)).toBe(3) // 0.3 / 0.1 is 2.9999999999999996 in floats
  })

  it('leaves a plain count of contracts alone (micro weight 1, absent, or a session saved before R2)', () => {
    expect(accountCapContracts(5, 1)).toBe(5)
    expect(accountCapContracts(5, undefined)).toBe(5)
    expect(accountCapContracts(3, null)).toBe(3)
  })

  it('is null for an uncapped account', () => {
    expect(accountCapContracts(null, 0.1)).toBeNull()
    expect(accountCapContracts(undefined, 1)).toBeNull()
  })

  it('then behaves as a cap of 50 contracts, summed across instruments', () => {
    const cap = accountCapContracts(5, 0.1)
    expect(positionCapMessage(50, cap, 'Order')).toBeNull()
    expect(positionCapMessage(51, cap, 'Order')).toContain('50-contract')
    expect(positionCapMessage(20, cap, 'Order', 30, 'MNQ')).toBeNull() // 30 MNQ + 20 MES = 50 micros
    expect(positionCapMessage(21, cap, 'Order', 30, 'MNQ')).not.toBeNull()
  })
})
