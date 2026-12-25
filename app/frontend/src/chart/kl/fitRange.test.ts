import { describe, expect, it } from 'vitest'
import { fitScrollIndex, fitSpan } from './cameraPreserve'

// klinecharts after scrollToDataIndex(i): the exclusive right edge is i + 2.
const visible = (scrollIndex: number, width: number) => ({ from: scrollIndex + 2 - width, to: scrollIndex + 2 })

describe('fitting a time range', () => {
  const times = Array.from({ length: 300 }, (_, i) => i * 300)

  it('shows the whole range, not just the half before its midpoint', () => {
    // A trade from bar 120 to 124, padded 15 bars each side.
    const span = fitSpan(times, 105 * 300, 139 * 300)!
    expect(span).toEqual({ first: 105, last: 139 })
    const view = visible(fitScrollIndex(span, 35), 35)
    expect(view).toEqual({ from: 105, to: 140 })
  })

  it('centres the range when the zoom was clamped and more bars fit', () => {
    const span = fitSpan(times, 100 * 300, 109 * 300)!
    const view = visible(fitScrollIndex(span, 30), 30)
    expect(view).toEqual({ from: 90, to: 120 })
  })

  it('counts bars, not seconds, across a session gap', () => {
    const gapped = [0, 300, 600, 90_000, 90_300]
    expect(fitSpan(gapped, 300, 90_000)).toEqual({ first: 1, last: 3 })
  })

  it('copes with a range past the loaded bars and with no bars', () => {
    expect(fitSpan(times, 10_000_000, 11_000_000)).toEqual({ first: 299, last: 299 })
    expect(fitSpan([], 0, 1)).toBeNull()
  })
})
