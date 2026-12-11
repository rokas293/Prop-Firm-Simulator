// Data-quality flags (#47): which cursor positions say the day is flagged.
import { describe, expect, it } from 'vitest'
import { dataFlagNotice, type DataDayFlag } from './dataFlags'

const at = (iso: string) => Date.parse(iso) / 1000
const FLAGS: DataDayFlag[] = [
  { date: '2025-11-28', kind: 'gap' },
  { date: '2025-11-28', kind: 'degraded' },
  { date: '2024-09-18', kind: 'degraded' },
]

describe('dataFlagNotice', () => {
  it('flags a gap on the whole trading day, from the evening before', () => {
    expect(dataFlagNotice(FLAGS, at('2025-11-27T23:30:00Z'))).toContain('Trading day 28 Nov 2025 has a gap')
  })

  it('flags a degraded date by its UTC date, and both when both apply', () => {
    expect(dataFlagNotice(FLAGS, at('2024-09-18T14:00:00Z'))).toContain('18 Sep 2024 (UTC) as degraded')
    const both = dataFlagNotice(FLAGS, at('2025-11-28T15:00:00Z'))
    expect(both).toContain('gap of an hour or more')
    expect(both).toContain('degraded')
  })

  it('says nothing elsewhere, or without a cursor', () => {
    expect(dataFlagNotice(FLAGS, at('2024-09-19T14:00:00Z'))).toBeNull()
    expect(dataFlagNotice(FLAGS, null)).toBeNull()
  })
})
