import { describe, expect, it } from 'vitest'
import {
  conventionOf, distinctConventions, mixedConventionNotice, staleConventionNotice, sessionConventionNote, CURRENT_ENGINE_CONVENTION,
} from './engineConvention'

describe('engine convention versions', () => {
  it('reads a missing version as 1 (made before R1)', () => {
    expect(conventionOf(undefined)).toBe(1)
    expect(conventionOf(null)).toBe(1)
    expect(conventionOf(2)).toBe(2)
  })

  it('lists the distinct versions, ascending', () => {
    expect(distinctConventions([2, undefined, 2, 1])).toEqual([1, 2])
  })

  it('warns only when the versions differ', () => {
    expect(mixedConventionNotice([2, 2], 'These runs')).toBeNull()
    expect(mixedConventionNotice([undefined, 1], 'These runs')).toBeNull()
    const msg = mixedConventionNotice([1, 2], 'These runs')
    expect(msg).toContain('These runs mix engine conventions')
    expect(msg).toContain('v1')
    expect(msg).toContain('v2')
  })

  it('flags a stored result that is not the convention the engine runs now', () => {
    expect(staleConventionNotice(CURRENT_ENGINE_CONVENTION, 'This comparison')).toBeNull()
    expect(staleConventionNotice(undefined, 'This comparison')).toContain('engine convention 1')
  })

  it('tells a session created before R1 that it keeps its rules, and says nothing for a current one', () => {
    expect(sessionConventionNote(CURRENT_ENGINE_CONVENTION)).toBeNull()
    const msg = sessionConventionNote(undefined)
    expect(msg).toContain('engine convention 1')
    expect(msg).toContain('keeps those rules')
  })
})
