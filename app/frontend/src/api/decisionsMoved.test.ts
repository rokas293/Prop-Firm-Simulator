import { describe, expect, it } from 'vitest'
import type { AutopilotState } from './types'
import { decisionsMoved } from './hooks'

const base = {
  decisions: { entry: 1, skip: 3, exit: 0 },
  trades: 0,
  rejections: 0,
  pending: [],
  position: null,
} as unknown as AutopilotState

describe('decisionsMoved', () => {
  it('is quiet when nothing a record shows has moved', () => {
    expect(decisionsMoved(base, { ...base })).toBe(false)
    expect(decisionsMoved(base, null)).toBe(false)
  })
  it('sees a new record', () => {
    expect(decisionsMoved(base, { ...base, decisions: { entry: 1, skip: 4, exit: 0 } })).toBe(true)
    expect(decisionsMoved(undefined, base)).toBe(true)
  })
  it('sees the broker complete a record without adding one (the fill a bar after the decision)', () => {
    const decided = { ...base, pending: [{ decided_time: 1 }] } as unknown as AutopilotState
    const filled = { ...base, position: { entry_time: 60 } } as unknown as AutopilotState
    expect(decisionsMoved(decided, filled)).toBe(true)
    expect(decisionsMoved(base, { ...base, rejections: 1 })).toBe(true)
  })
})
