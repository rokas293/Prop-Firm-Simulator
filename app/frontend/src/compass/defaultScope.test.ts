import { describe, expect, it } from 'vitest'
import { defaultScope } from './defaultScope'

describe('defaultScope', () => {
  const split = '2024-10-14'
  it('opens a run on in-sample, so one ending before the split is not an empty view', () => {
    expect(defaultScope({ date_from: '2021-07-16', is_oos_split_date: split })).toBe('is')
  })
  it('opens on in-sample while the run is loading or has no split', () => {
    expect(defaultScope(undefined)).toBe('is')
    expect(defaultScope({ date_from: '2025-01-02', is_oos_split_date: null })).toBe('is')
  })
  it('opens a wholly out-of-sample run on out-of-sample', () => {
    expect(defaultScope({ date_from: split, is_oos_split_date: split })).toBe('oos')
  })
})
