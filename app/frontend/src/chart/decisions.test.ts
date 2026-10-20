import { describe, expect, it } from 'vitest'
import type { DecisionRecord } from '../api/types'
import {
  ALL_DECISION_KINDS,
  executionSummary,
  formatInputValue,
  grewKind,
  previousDecision,
  levelsFor,
  mergeLevelsByPrice,
  newestOfKind,
  pausedBy,
  pauseToast,
  planLabels,
  visibleDecisions,
  type LabelCandidate,
} from './decisions'
import { buildDecisionLevelOverlays, buildDecisionMarkerOverlays, DECISION_GROUP } from './kl/decisionOverlay'

function rec(over: Partial<DecisionRecord> & Pick<DecisionRecord, 'id' | 'kind' | 'time'>): DecisionRecord {
  return {
    leg: 'continuation',
    session: 'ny',
    trading_day: '2023-03-07',
    code: 'continuation_entry',
    label: 'NY open · spike up 6.25 pt · continuation long · SL 10 pt / TP 1.5R',
    short: 'long · continuation',
    inputs: [],
    levels: [],
    order: null,
    execution: null,
    exit: null,
    trade_key: null,
    trade_id: null,
    ...over,
  }
}

const RECORDS: DecisionRecord[] = [
  rec({ id: 'a', kind: 'entry', time: 1000 }),
  rec({ id: 'b', kind: 'skip', time: 1060, short: 'skip · no consolidation' }),
  rec({ id: 'c', kind: 'exit', time: 1120 }),
  rec({ id: 'd', kind: 'entry', time: 1180 }),
]

describe('step to next / previous decision', () => {
  it('previousDecision: the newest strictly before the cursor, of the kinds on, never a later one', () => {
    expect(previousDecision(RECORDS, 1000, ALL_DECISION_KINDS)).toBeNull()
    expect(previousDecision(RECORDS, 1060, ALL_DECISION_KINDS)?.id).toBe('a')
    expect(previousDecision(RECORDS, 1150, ALL_DECISION_KINDS)?.id).toBe('c')
    // A decision AT the cursor is "here", not "previous"; a later one is not in reach.
    expect(previousDecision(RECORDS, 1180, ALL_DECISION_KINDS)?.id).toBe('c')
    expect(previousDecision(RECORDS, 1150, { entry: true, exit: false, skip: false })?.id).toBe('a')
    expect(previousDecision(RECORDS, null, ALL_DECISION_KINDS)).toBeNull()
  })

  it('grewKind: which switched-on kind a step produced, entries first', () => {
    const before = { entry: 1, skip: 2, exit: 0 }
    expect(grewKind(before, { entry: 1, skip: 2, exit: 0 }, ALL_DECISION_KINDS)).toBeNull()
    expect(grewKind(before, { entry: 1, skip: 3, exit: 0 }, ALL_DECISION_KINDS)).toBe('skip')
    expect(grewKind(before, { entry: 2, skip: 3, exit: 1 }, ALL_DECISION_KINDS)).toBe('entry')
    expect(grewKind(before, { entry: 1, skip: 3, exit: 0 }, { entry: true, exit: true, skip: false })).toBeNull()
    expect(grewKind(null, { entry: 1, skip: 0, exit: 0 }, ALL_DECISION_KINDS)).toBe('entry')
    expect(grewKind(before, null, ALL_DECISION_KINDS)).toBeNull()
  })
})

describe('visibleDecisions: nothing before the cursor has passed its bar', () => {
  it('hides a decision until the cursor reaches the bar it was decided on', () => {
    expect(visibleDecisions(RECORDS, 999, ALL_DECISION_KINDS)).toEqual([])
    expect(visibleDecisions(RECORDS, 1000, ALL_DECISION_KINDS).map((r) => r.id)).toEqual(['a'])
    expect(visibleDecisions(RECORDS, 1119, ALL_DECISION_KINDS).map((r) => r.id)).toEqual(['a', 'b'])
    expect(visibleDecisions(RECORDS, 1120, ALL_DECISION_KINDS).map((r) => r.id)).toEqual(['a', 'b', 'c'])
  })

  it('a rewound cursor hides what is now ahead of it', () => {
    expect(visibleDecisions(RECORDS, 1200, ALL_DECISION_KINDS)).toHaveLength(4)
    expect(visibleDecisions(RECORDS, 1060, ALL_DECISION_KINDS).map((r) => r.id)).toEqual(['a', 'b'])
  })

  it('shows nothing while the cursor is unknown (never "everything")', () => {
    expect(visibleDecisions(RECORDS, null, ALL_DECISION_KINDS)).toEqual([])
  })

  it('applies the kind filters', () => {
    const noSkips = { ...ALL_DECISION_KINDS, skip: false }
    expect(visibleDecisions(RECORDS, 2000, noSkips).map((r) => r.id)).toEqual(['a', 'c', 'd'])
    expect(visibleDecisions(RECORDS, 2000, { entry: false, exit: false, skip: false })).toEqual([])
  })
})

describe('pausedBy', () => {
  const none = { entry: 1, skip: 4, exit: 1 }
  it('never pauses when off, or when nothing new was decided', () => {
    expect(pausedBy(none, { entry: 2, skip: 4, exit: 1 }, 'off')).toBeNull()
    expect(pausedBy(none, none, 'entries_skips')).toBeNull()
  })
  it('pauses at a new entry', () => {
    expect(pausedBy(none, { entry: 2, skip: 4, exit: 1 }, 'entries')).toBe('entry')
    expect(pausedBy(none, { entry: 2, skip: 5, exit: 1 }, 'entries_skips')).toBe('entry')
  })
  it('pauses at a skip only when asked to', () => {
    const next = { entry: 1, skip: 5, exit: 1 }
    expect(pausedBy(none, next, 'entries')).toBeNull()
    expect(pausedBy(none, next, 'entries_skips')).toBe('skip')
  })
  it('does not pause for an exit', () => {
    expect(pausedBy(none, { entry: 1, skip: 4, exit: 2 }, 'entries_skips')).toBeNull()
  })
  it('treats missing counts as zero (a first run)', () => {
    expect(pausedBy(null, { entry: 1, skip: 0, exit: 0 }, 'entries')).toBe('entry')
    expect(pausedBy(undefined, undefined, 'entries')).toBeNull()
  })
})

describe('newestOfKind', () => {
  it('is the latest of that kind at or before the cursor', () => {
    expect(newestOfKind(RECORDS, 'entry', 2000)?.id).toBe('d')
    expect(newestOfKind(RECORDS, 'entry', 1100)?.id).toBe('a')
    expect(newestOfKind(RECORDS, 'skip', 900)).toBeNull()
  })
})

describe('levelsFor', () => {
  const entry = rec({
    id: 'e',
    kind: 'entry',
    time: 10,
    levels: [{ key: 'fair_value', label: 'Fair value', price: 100, role: 'fair_value' }],
    execution: { status: 'pending' },
  })
  it('draws the record’s own levels, and stop / target only once it has filled', () => {
    expect(levelsFor(entry).map((l) => l.key)).toEqual(['fair_value'])
    const filled = { ...entry, execution: { status: 'filled', price: 101, sl_price: 91, tp_price: 116 } }
    expect(levelsFor(filled).map((l) => [l.key, l.price])).toEqual([
      ['fair_value', 100],
      ['sl', 91],
      ['tp', 116],
    ])
  })
  it('does not repeat a level an exit record already carries', () => {
    const exit = rec({
      id: 'x',
      kind: 'exit',
      time: 11,
      levels: [{ key: 'sl', label: 'Stop loss', price: 91, role: 'sl' }],
      execution: { status: 'filled', sl_price: 91 },
    })
    expect(levelsFor(exit)).toHaveLength(1)
  })
})

describe('formatInputValue', () => {
  const fmt = (p: number) => p.toFixed(2)
  const base = { key: 'k', label: 'L', used: true }
  it('formats prices, distances, ratios and words', () => {
    expect(formatInputValue({ ...base, value: 20048.25, unit: 'price' }, fmt)).toBe('20048.25')
    expect(formatInputValue({ ...base, value: -6.25, unit: 'pt' }, fmt)).toBe('-6.25 pt')
    expect(formatInputValue({ ...base, value: 3, unit: 'min' }, fmt)).toBe('3 min')
    expect(formatInputValue({ ...base, value: 0.5, unit: 'x' }, fmt)).toBe('0.50×')
    expect(formatInputValue({ ...base, value: 'close_vs_fair_value', unit: '' }, fmt)).toBe('close vs fair value')
    expect(formatInputValue({ ...base, value: null, unit: 'price' }, fmt)).toBe('—')
  })
})

describe('executionSummary', () => {
  const fmt = (p: number) => p.toFixed(2)
  it('says what became of the order', () => {
    expect(executionSummary(rec({ id: 'p', kind: 'entry', time: 1, execution: { status: 'pending' } }), fmt)).toMatch(/next bar/)
    expect(
      executionSummary(rec({ id: 'f', kind: 'entry', time: 1, execution: { status: 'filled', price: 12.5 } }), fmt),
    ).toBe('Filled at 12.50 on the next bar’s open')
    expect(
      executionSummary(rec({ id: 'r', kind: 'entry', time: 1, execution: { status: 'rejected', reason: 'position_limit' } }), fmt),
    ).toMatch(/position limit/)
    expect(executionSummary(rec({ id: 's', kind: 'skip', time: 1 }), fmt)).toBeNull()
  })
})

describe('planLabels', () => {
  const cand = (over: Partial<LabelCandidate> & { id: string }): LabelCandidate => ({
    kind: 'entry',
    x: 100,
    selected: false,
    time: 1,
    full: 'a long reason label',
    short: 'short',
    ...over,
  })

  it('labels every marker with its short text, the selected one too (the panel has the full text)', () => {
    expect(planLabels([cand({ id: 'a' })], 800).labels.get('a')).toEqual({ text: 'short', side: 'right' })
    expect(planLabels([cand({ id: 'a', selected: true })], 800).labels.get('a')).toEqual({ text: 'short', side: 'right' })
  })

  it('puts a colliding label on the other side of its marker, and drops it when neither side is free', () => {
    const { labels } = planLabels(
      [cand({ id: 'a', x: 100, selected: true }), cand({ id: 'b', x: 100, time: 0 }), cand({ id: 'c', x: 100, time: -1 })],
      800,
    )
    expect(labels.get('a')).toEqual({ text: 'short', side: 'right' })
    expect(labels.get('b')).toEqual({ text: 'short', side: 'left' })
    expect(labels.get('c')?.text).toBe('')
  })

  it('ranks the selected decision first, then entries before exits before skips', () => {
    const { labels } = planLabels(
      [
        cand({ id: 'skip', kind: 'skip', x: 20, time: 9, full: 'skip label', short: 'skip' }),
        cand({ id: 'entry', kind: 'entry', x: 20, time: 1 }),
        cand({ id: 'sel', kind: 'skip', x: 20, selected: true, time: 0, full: 'selected label', short: 'sel' }),
      ],
      800,
    )
    expect(labels.get('sel')?.text).toBe('sel')
    expect(labels.get('entry')?.text).toBe('')
    expect(labels.get('skip')?.text).toBe('')
  })

  it('flips to the left of a marker near the right edge, and drops a label with no room anywhere', () => {
    const near = planLabels([cand({ id: 'a', x: 780 })], 800).labels.get('a')
    expect(near?.side).toBe('left')
    expect(near?.text).toBe('short')
    expect(planLabels([cand({ id: 'a', x: 20, full: 'x'.repeat(200), short: 'y'.repeat(200) })], 100).labels.get('a')?.text).toBe('')
  })

  it('leaves an off-screen marker without a label', () => {
    expect(planLabels([cand({ id: 'a', x: null })], 800).labels.get('a')?.text).toBe('')
  })
})

describe('pauseToast', () => {
  it('names what stopped the replay, not the whole label', () => {
    expect(pauseToast({ kind: 'entry', short: 'long · continuation' })).toBe('Paused at entry · long')
    expect(pauseToast({ kind: 'exit', short: 'stop loss' })).toBe('Paused at exit')
    expect(pauseToast({ kind: 'skip', short: 'skip · no consolidation' })).toBe('Paused at skip')
  })
})

describe('overlays', () => {
  const palette = { bg: '#000', text: '#fff', textMuted: '#999', accent: '#08f' }
  it('builds one clickable marker per decision, the selected one above the rest', () => {
    const clicked: string[] = []
    const overlays = buildDecisionMarkerOverlays(
      [
        { id: 'a', kind: 'entry', timestamp: 60_000, anchorPrice: 10, stack: 0, selected: false, text: '', side: 'right' },
        { id: 'b', kind: 'skip', timestamp: 60_000, anchorPrice: 10, stack: 1, selected: true, text: 't', side: 'left' },
      ],
      palette,
      (id) => clicked.push(id),
    )
    expect(overlays.map((o) => o.groupId)).toEqual([DECISION_GROUP, DECISION_GROUP])
    expect(overlays[1].zLevel).toBeGreaterThan(overlays[0].zLevel ?? 0)
    overlays[0].onClick?.({} as never)
    overlays[1].onClick?.({} as never)
    expect(clicked).toEqual(['a', 'b'])
    expect(overlays[0].points?.[0]).toEqual({ timestamp: 60_000, value: 10 })
  })

  it('builds a line per level', () => {
    const lines = buildDecisionLevelOverlays(
      [{ key: 'sl', role: 'sl', price: 90, text: 'Stop loss 90.00' }],
      0,
      { bg: '#000', text: '#fff', textMuted: '#999', warning: '#f80', positive: '#0a0' },
    )
    expect(lines).toHaveLength(1)
    expect(lines[0].points?.[0].value).toBe(90)
  })
})

describe('mergeLevelsByPrice', () => {
  it('draws two levels at one price as one line with both names', () => {
    const merged = mergeLevelsByPrice([
      { key: 'break', label: 'Level broken', price: 100, role: 'bos' },
      { key: 'swing_high', label: 'Swing high', price: 100, role: 'swing' },
      { key: 'swing_low', label: 'Swing low', price: 90, role: 'swing' },
    ])
    expect(merged.map((l) => [l.label, l.price])).toEqual([
      ['Level broken · Swing high', 100],
      ['Swing low', 90],
    ])
  })
})

describe('planLabels: repeated skip reasons', () => {
  it('words a skip once per stretch and labels it again once it is far away', () => {
    const skip = (id: string, x: number, time: number) => ({
      id, kind: 'skip' as const, x, selected: false, time, full: 'skip · no consolidation', short: 'skip · no consolidation',
    })
    const { labels } = planLabels([skip('a', 100, 3), skip('b', 220, 2), skip('c', 700, 1)], 1200)
    expect(labels.get('a')?.text).toBe('skip · no consolidation')
    expect(labels.get('b')?.text).toBe('')
    expect(labels.get('c')?.text).toBe('skip · no consolidation')
  })
  it('always words the selected one', () => {
    const { labels } = planLabels(
      [
        { id: 'a', kind: 'skip', x: 100, selected: false, time: 3, full: 'skip · x', short: 'skip · x' },
        { id: 'b', kind: 'skip', x: 140, selected: true, time: 1, full: 'skip · x', short: 'skip · x' },
      ],
      800,
    )
    expect(labels.get('b')?.text).toBe('skip · x')
  })
})
