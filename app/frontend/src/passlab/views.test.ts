import { describe, expect, it } from 'vitest'
import type { PassLabConfigDetail, PassLabGridRow, PassLabInstrumentSummary } from '../api/types'
import {
  accountsRows, barPath, daysRows, dedupLabel, describeConfig, evenTicks, evidenceLabel, failParts, fmtAccounts, fmtCi, fmtDays,
  fmtCiR, fmtGap, fmtGapRange, fmtGapShort, fmtR, fmtRank, fmtRate, fmtT, gapScale, gapSentence, headlineGapClass, gapTextClass, heatFill, heatGrid, linePath, linear, niceMax, niceTicks,
  signalSetLabel, stressNote,
  sampleButtons, sentence, settingsOf, swarm, withSettings, SYNTHETIC_BANNER,
} from './views'

function row(over: Partial<PassLabGridRow> = {}): PassLabGridRow {
  return {
    id: 'x', risk_usd: 1000, target_r: 3, max_trades: 2, profit_stop: null, dll_on: true, consistency: 0.55,
    session_arm: 'first_signal', pass_rate: 0.3, null_pass_rate: 0.2, gap: 0.1, gap_ci: { L60: [-0.02, 0.2] },
    accounts_per_pass: 3.33, duplicate_of: null, duplicates: 1, evidence: false, t: 1, placebo_gap_range: [0, 0.1], anti_a_gap: -0.1, ...over,
  }
}

function instrument(symbol: string, evidence_ids: string[]): PassLabInstrumentSummary {
  return {
    symbol, evidence_ids, n_nominal: 640, n_distinct: 480, n_starts: 779, largest_gap: 0.1, largest_gap_id: 'x', benchmark: [],
    touches: {}, first_signal_session_share: null, floor_overshoot_max: 0,
    placebo: { rotation_values: [], largest_rotation: 0, a_largest_gap: 0, a_rank: 1, above_rotations: false, label: '', anti_a_largest: 0 },
    max_t: { a_largest: null, seed_largest: [], a_rank: null, zero_spread_configs: 0, zero_spread_a_above: 0, seed_undefined_cells: 0 },
    gross_r: [],
  }
}

describe('the banner text', () => {
  it('is the exact wording that was asked for', () => {
    expect(SYNTHETIC_BANNER).toBe('SYNTHETIC DATA — not results')
  })
})

describe('number formats', () => {
  it('always signs a gap, in points, with a real minus', () => {
    expect(fmtGap(0.142)).toBe('+14.2 pts')
    expect(fmtGap(-0.031)).toBe('−3.1 pts')
    expect(fmtGapShort(0.05)).toBe('+5.0')
  })

  it('never signs a gap that rounds to zero', () => {
    expect(fmtGap(0)).toBe('0.0 pts')
    expect(fmtGap(0.0001)).toBe('0.0 pts')
    expect(fmtGap(-0.0001)).toBe('0.0 pts')
  })

  it('writes a CI with both ends signed', () => {
    expect(fmtCi([-0.012, 0.284])).toBe('−1.2 to +28.4 pts')
  })

  it('shows undefined values as undefined, never as zero or infinity', () => {
    expect(fmtAccounts(null)).toBe('undefined')
    expect(fmtAccounts(4)).toBe('4.0')
    expect(fmtRate(null)).toBe('n/a')
    expect(fmtRate(0)).toBe('0.0%')
    expect(fmtDays(null)).toBe('n/a')
    expect(fmtDays(12)).toBe('12 days')
    expect(fmtDays(12.5)).toBe('12.5 days')
  })

  it('capitalises the server caveat without changing its words', () => {
    expect(sentence('best of 640 configs, in-sample: optimistic until OOS confirms.')).toBe(
      'Best of 640 configs, in-sample: optimistic until OOS confirms.',
    )
  })
})

describe('configs', () => {
  it('labels a duplicate class and stays silent on a config that is its own class', () => {
    expect(dedupLabel(4)).toBe('≡ 4 configs')
    expect(dedupLabel(1)).toBe('')
  })

  it('describes every dimension of a config', () => {
    expect(describeConfig(row())).toBe('$1,000 · 3R · 2/day · no stop · DLL on · 55% · first signal')
    expect(describeConfig(row({ profit_stop: 1500, dll_on: false, consistency: 0.5, session_arm: 'ny_only' }))).toBe(
      '$1,000 · 3R · 2/day · $1,500 stop · DLL off · 50% · NY open only',
    )
  })
})

describe('the risk-by-target grid', () => {
  const rows = [250, 500].flatMap((risk_usd) =>
    [1, 3].flatMap((target_r) =>
      [true, false].map((dll_on) => row({ id: `${risk_usd}-${target_r}-${dll_on}`, risk_usd, target_r, dll_on })),
    ),
  )

  it('places each config by risk and target at the chosen settings', () => {
    const grid = heatGrid(rows, settingsOf(row({ dll_on: false })))
    expect(grid.risks).toEqual([250, 500])
    expect(grid.targets).toEqual([1, 3])
    expect(grid.cells[1][0]?.id).toBe('250-3-false')
    expect(grid.cells.flat().every((c) => c?.dll_on === false)).toBe(true)
  })

  it('leaves a hole rather than guessing when a config is absent', () => {
    const grid = heatGrid(rows.filter((r) => r.id !== '500-1-true'), settingsOf(row()))
    expect(grid.cells[0][1]).toBeNull()
  })

  it('keeps risk and target when a setting changes', () => {
    expect(withSettings(rows, rows[0], { dll_on: false })?.id).toBe('250-1-false')
  })

  it('returns nothing for a setting that does not exist', () => {
    expect(withSettings(rows, rows[0], { max_trades: 9 })).toBeNull()
  })

  it('moves to another risk or target, keeping the settings', () => {
    expect(withSettings(rows, rows[0], { risk_usd: 500 })?.id).toBe('500-1-true')
    expect(withSettings(rows, rows[0], { target_r: 3, dll_on: false })?.id).toBe('250-3-false')
    expect(withSettings(rows, rows[0], { risk_usd: 999 })).toBeNull()
  })
})

describe('the gap colour scale', () => {
  it('is one scale per instrument, from the largest absolute gap', () => {
    expect(gapScale([row({ gap: 0.02 }), row({ gap: -0.09 }), row({ gap: 0.05 })])).toBe(0.09)
  })

  it('is neutral at zero and picks the hue by sign', () => {
    expect(heatFill(0, 0.1)).toBe('var(--color-surface-2)')
    expect(heatFill(0.05, 0)).toBe('var(--color-surface-2)')
    expect(heatFill(0.1, 0.1)).toContain('--color-heat-positive')
    expect(heatFill(-0.1, 0.1)).toContain('--color-heat-negative')
  })

  it('caps the fill, so text stays readable on the strongest cell', () => {
    expect(heatFill(0.5, 0.1)).toContain('48%')
  })

  it('keeps a modest gap visible beside one extreme config', () => {
    const mix = Number(heatFill(0.14, 0.37).match(/(\d+)%/)?.[1])
    expect(mix).toBeGreaterThanOrEqual(25)
    expect(mix).toBeLessThan(48)
  })

  it('keeps red and green away from the cells and on the numbers', () => {
    for (const gap of [0.1, -0.1]) {
      expect(heatFill(gap, 0.1)).not.toContain('--color-positive')
      expect(heatFill(gap, 0.1)).not.toContain('--color-negative')
    }
    expect(gapTextClass(0.1)).toBe('text-positive-fg')
  })

  it('leaves a gap that rounds to zero uncoloured', () => {
    expect(gapTextClass(0.0001)).toBe('text-text')
    expect(gapTextClass(0.1)).toBe('text-positive-fg')
    expect(gapTextClass(-0.1)).toBe('text-negative-fg')
  })
})

describe('report-only values', () => {
  it('signs gross R to three places', () => {
    expect(fmtR(0.0123)).toBe('+0.012')
    expect(fmtR(-0.09)).toBe('−0.090')
    expect(fmtR(0)).toBe('0.000')
    expect(fmtCiR([-0.02, 0.05])).toBe('−0.020 to +0.050')
    expect(fmtCiR(undefined)).toBe('n/a')
  })

  it('never shows an undefined t or period count as a number', () => {
    expect(fmtT(null)).toBe('undefined')
    expect(fmtT(2.345)).toBe('2.35')
    expect(fmtRank(null)).toBe('undefined')
    expect(fmtRank(2)).toBe('2 of 21')
  })

  it('reads a placebo range in points, signed', () => {
    expect(fmtGapRange([-0.012, 0.05])).toBe('−1.2 to +5.0 pts')
  })

  it('states the stressed terms from the file, and nothing if they are absent', () => {
    expect(stressNote({ slippage_ticks: 2, commission_add_usd: 0.5 })).toBe('2 ticks of slippage, commission +$0.50 per round turn')
    expect(stressNote(undefined)).toBe('')
  })

  it('names the signal sets', () => {
    expect(signalSetLabel('all')).toBe('All signals')
    expect(signalSetLabel('ny')).toBe('NY only')
  })
})

describe('scales and paths', () => {
  it('maps a domain to a range, including an inverted one', () => {
    expect(linear([0, 1], [100, 0])(0.25)).toBe(75)
    expect(linear([2, 2], [0, 10])(2)).toBe(5)
  })

  it('breaks a line at an undefined point instead of joining across it', () => {
    expect(linePath([{ x: 0, y: 0 }, { x: 1, y: 1 }, null, { x: 3, y: 3 }])).toBe('M0.00 0.00L1.00 1.00M3.00 3.00')
  })

  it('draws no bar at zero height and rounds only the data end', () => {
    expect(barPath(0, 10, 50, 50)).toBe('')
    const path = barPath(0, 10, 10, 50)
    expect(path.startsWith('M0 50V14')).toBe(true)
    expect(path.endsWith('V50Z')).toBe(true)
  })

  it('rounds an axis maximum up to a clean number', () => {
    expect(niceMax(0)).toBe(1)
    expect(niceMax(37)).toBe(50)
    expect(niceMax(0.3)).toBe(0.5)
    expect(evenTicks(100, 4)).toEqual([0, 25, 50, 75, 100])
  })

  it('gives clean tick values, with no 6.25 or 18.75', () => {
    expect(niceTicks(25)).toEqual([0, 5, 10, 15, 20, 25])
    expect(niceTicks(50)).toEqual([0, 10, 20, 30, 40, 50])
    expect(niceTicks(1)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1])
    expect(niceTicks(0)).toEqual([0])
  })

  it('stacks dots that would overlap and keeps every one', () => {
    const placed = swarm([10, 11, 50], 8)
    expect(placed).toHaveLength(3)
    expect(placed.find((p) => p.index === 0)?.level).toBe(0)
    expect(placed.find((p) => p.index === 1)?.level).toBe(1)
    expect(placed.find((p) => p.index === 2)?.level).toBe(0)
  })
})

describe('chart inputs', () => {
  const detail = {
    fail_split: { passed: 0.2, mll: 0.5, dll_dead: 0.1, timeout: 0.2, timeout_target_hit: 0.05 },
    null_fail_split: { passed: 0.1, mll: 0.6, dll_dead: 0.1, timeout: 0.2, timeout_target_hit: 0.02 },
  }

  it('keeps fail-split parts whole, and leaves the sub-share out of the sum', () => {
    const parts = failParts(detail)
    expect(parts.map((p) => p.key)).toEqual(['passed', 'mll', 'dll_dead', 'timeout'])
    expect(parts.reduce((sum, p) => sum + p.strategy, 0)).toBeCloseTo(1)
    expect(parts.reduce((sum, p) => sum + p.nullShare, 0)).toBeCloseTo(1)
  })

  it('never paints a failure part in the hue that means passed or in red', () => {
    const parts = failParts(detail)
    expect(parts[0].color).toContain('--color-positive')
    expect(parts.slice(1).every((p) => !p.color.includes('--color-positive') && !p.color.includes('--color-negative'))).toBe(true)
  })

  it('numbers accounts from 1 and passes an undefined point through', () => {
    const rows = accountsRows({
      accounts_curve: [0.1, null], null_accounts_curve: [0.05, 0.1], accounts_curve_fixed_set: [0.1, 0.2],
      null_accounts_curve_fixed_set: [0.05, 0.1], accounts_curve_independent: [0.1, 0.19], null_accounts_curve_independent: [0.05, 0.0975],
    } as PassLabConfigDetail)
    expect(rows[0].k).toBe(1)
    expect(rows[1].strategy).toBeNull()
    expect(rows[1].independent).toBe(0.19)
  })

  it('numbers days from 1', () => {
    expect(daysRows({ days_to_pass_hist: [3, 0], null_days_to_pass_hist: [1.5, 2] })).toEqual([
      { day: 1, strategy: 3, nullMean: 1.5 },
      { day: 2, strategy: 0, nullMean: 2 },
    ])
  })
})

describe('evidence wording', () => {
  it('states a failure plainly', () => {
    expect(evidenceLabel({ evidence: false }, 'MES', [instrument('MES', []), instrument('MNQ', [])])).toBe('Does not meet the evidence rule')
  })

  it('labels a qualifier as one instrument only when the other has none', () => {
    expect(evidenceLabel({ evidence: true }, 'MES', [instrument('MES', ['a']), instrument('MNQ', [])])).toBe(
      'Meets the evidence rule on one instrument only',
    )
  })

  it('drops the label when both instruments have a qualifier', () => {
    expect(evidenceLabel({ evidence: true }, 'MES', [instrument('MES', ['a']), instrument('MNQ', ['b'])])).toBe('Meets the evidence rule')
  })
})

describe('sample replay buttons', () => {
  const off = { sample_rerun: { enabled: false, reason: 'off' } }
  const on = { sample_rerun: { enabled: true, reason: null } }

  it('are disabled while replay is off, whatever attempts exist', () => {
    const buttons = sampleButtons(off, { sample_start: { passed: '2022-01-03', failed: '2022-01-04' } })
    expect(buttons.map((b) => b.disabled)).toEqual([true, true])
    expect(buttons[0].date).toBe('2022-01-03')
  })

  it('are enabled only when replay is on and that attempt exists', () => {
    const buttons = sampleButtons(on, { sample_start: { passed: null, failed: '2022-01-04' } })
    expect(buttons.find((b) => b.outcome === 'passed')?.disabled).toBe(true)
    expect(buttons.find((b) => b.outcome === 'failed')?.disabled).toBe(false)
  })
})

describe('the headline gap colour', () => {
  const ci = (lo: number, hi: number) => ({ L60: [lo, hi] })

  it('stays neutral while the interval covers zero and the rule is not met', () => {
    expect(headlineGapClass({ gap: 0.06, gap_ci: ci(-0.04, 0.15), evidence: false })).toBe('text-text')
    expect(headlineGapClass({ gap: -0.06, gap_ci: ci(-0.15, 0.04), evidence: false })).toBe('text-text')
  })

  it('takes the number colour once the interval excludes zero or the rule is met', () => {
    expect(headlineGapClass({ gap: 0.1, gap_ci: ci(0.02, 0.18), evidence: false })).toBe('text-positive-fg')
    expect(headlineGapClass({ gap: -0.1, gap_ci: ci(-0.18, -0.02), evidence: false })).toBe('text-negative-fg')
    expect(headlineGapClass({ gap: 0.2, gap_ci: ci(-0.01, 0.3), evidence: true })).toBe('text-positive-fg')
  })
})

describe('the plain line under the gap', () => {
  const ci = (lo: number, hi: number) => ({ L60: [lo, hi] })

  it('says not distinguishable when the interval covers zero and the rule is not met', () => {
    expect(gapSentence({ gap: 0.06, gap_ci: ci(-0.04, 0.15), evidence: false }, 320)).toBe('6 pts better than random — not distinguishable')
  })

  it('does not call an interval above zero a result, since the best of many random configs reaches as far', () => {
    expect(gapSentence({ gap: 0.1, gap_ci: ci(0.02, 0.18), evidence: false }, 320)).toBe(
      '10 pts better than random — above zero, but not past the best-of-320 benchmark',
    )
  })

  it('states the evidence rule only when the server says it is met', () => {
    expect(gapSentence({ gap: 0.2, gap_ci: ci(0.1, 0.3), evidence: true }, 320)).toBe('20 pts better than random — meets the evidence rule')
    expect(gapSentence({ gap: 0.2, gap_ci: ci(0.1, 0.3), evidence: true }, 320, true)).toContain('on one instrument only')
  })

  it('reads a negative gap as worse, and a zero as the same', () => {
    expect(gapSentence({ gap: -0.034, gap_ci: ci(-0.08, 0.01), evidence: false }, 320)).toBe('3.4 pts worse than random — not distinguishable')
    expect(gapSentence({ gap: -0.05, gap_ci: ci(-0.09, -0.01), evidence: false }, 320)).toContain('behind random beyond the noise')
    expect(gapSentence({ gap: 0.0004, gap_ci: ci(-0.01, 0.01), evidence: false }, 320)).toBe('Same as random entries, to the decimal shown')
  })
})
