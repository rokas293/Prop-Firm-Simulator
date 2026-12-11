// Data versions (#47): when a view says which bars its numbers come from.
import { describe, expect, it } from 'vitest'
import { dataVersionOf, dataVersionTag, dataVersionTitle, mixedDataNotice, sessionDataNote } from './dataVersion'

describe('data versions', () => {
  it('treats a result with none as version 1', () => {
    expect(dataVersionOf(undefined)).toBe(1)
    expect(dataVersionOf(null)).toBe(1)
  })

  it('tags a result with the version of its bars', () => {
    expect(dataVersionTag(undefined)).toBe('data v1')
    expect(dataVersionTag(2)).toBe('data v2')
    expect(dataVersionTag([2, 1, 2])).toBe('data v1 + v2')
    expect(dataVersionTitle(2)).toContain('rolled by volume')
    expect(dataVersionTitle([1, 2])).toContain('until expiry; v2')
  })

  it('warns only when the versions differ', () => {
    expect(mixedDataNotice([undefined, 1], 'These runs')).toBeNull()
    expect(mixedDataNotice([1, 2], 'These runs')).toContain('These runs mix data versions (v1')
  })

  it('says nothing on a version 1 session while version 1 is current', () => {
    expect(sessionDataNote(1, 1)).toBeNull()
    expect(sessionDataNote(undefined, undefined)).toBeNull()
    expect(sessionDataNote(1, 2)).toContain('data version 1')
    expect(sessionDataNote(2, 2)).toContain('closed for roll')
  })
})
