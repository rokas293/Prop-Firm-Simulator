import { describe, expect, it } from 'vitest'
import { COLUMNS, MANUAL_COLUMNS } from './tradeColumns'

// Right edge of a column, in px from the panel's left.
const rightEdge = (columns: typeof COLUMNS, key: string) => {
  const i = columns.findIndex((c) => c.key === key)
  return columns.slice(0, i + 1).reduce((sum, c) => sum + c.width, 0)
}

describe('trade list columns', () => {
  // The panel is 420 px at 1280 wide in the default layout and 340 px in "Chart-focused".
  it.each([['run', COLUMNS], ['manual', MANUAL_COLUMNS]] as const)('keeps P&L and R on screen (%s)', (_, columns) => {
    expect(rightEdge(columns, 'pnl_usd')).toBeLessThanOrEqual(330)
    expect(rightEdge(columns, 'r_multiple')).toBeLessThanOrEqual(330)
  })

  it('lists every column once', () => {
    for (const columns of [COLUMNS, MANUAL_COLUMNS]) expect(new Set(columns.map((c) => c.key)).size).toBe(columns.length)
  })
})
