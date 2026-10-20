import { describe, expect, it } from 'vitest'
import { estimateLine, fmtDuration, fmtSpan, progressLine } from './compareJob'

describe('compare job copy', () => {
  it('durations people can plan around', () => {
    expect(fmtDuration(20)).toBe('under a minute')
    expect(fmtDuration(240)).toBe('about 4 min')
    expect(fmtDuration(3900)).toBe('about 1 h 05 min')
    expect(fmtDuration(Number.NaN)).toBe('')
  })

  it('spans in the largest sensible unit', () => {
    expect(fmtSpan(1)).toBe('1 day')
    expect(fmtSpan(12)).toBe('12 days')
    expect(fmtSpan(90)).toBe('3 months')
    expect(fmtSpan(365)).toBe('1 year')
    expect(fmtSpan(730)).toBe('2 years')
  })

  it('the estimate names the cost before it starts, and says when it is a guess', () => {
    expect(estimateLine({ window_days: 730, variants: 3, est_seconds: 1500, basis: 'measured' })).toBe('3 configs over 2 years: about 25 min')
    expect(estimateLine({ window_days: 12, variants: 2, est_seconds: 30, basis: 'default' })).toContain('a first guess')
  })

  it('progress names the config, the percentage and the time left once known', () => {
    expect(progressLine({ variants: 3, run_index: 1, run_label: 'SL 8', fraction: 0.456, eta_seconds: 130 })).toBe('Config 2 of 3 · SL 8 · 45% · about 2 min left')
    expect(progressLine({ variants: 3, run_index: 0, run_label: null, fraction: 0.01, eta_seconds: null })).toBe('Config 1 of 3 · 1%')
  })
})
