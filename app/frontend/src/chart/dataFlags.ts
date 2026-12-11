// Data-quality flags (#47), sent with the session from propbt/config/data_days.yaml. Bars are never
// edited, so replay shows a flagged day as it is and says so. No gap length is given: at the day's
// open the trader has not reached the gap yet.
import { fmtIsoDateLong } from '../timeFormat'
import { tradingDayKey } from './dailyLockRule'

export interface DataDayFlag {
  // 'degraded': a UTC date the data vendor marks. 'gap': a trading day with an hour or more missing.
  date: string
  kind: 'degraded' | 'gap'
}

// What to say with the cursor at `cursorTime` (unix seconds), or null when its day has no flag.
export function dataFlagNotice(flags: readonly DataDayFlag[], cursorTime: number | null): string | null {
  if (cursorTime === null) return null
  const tradingDay = tradingDayKey(cursorTime)
  const utcDate = new Date(cursorTime * 1000).toISOString().slice(0, 10)
  const notes: string[] = []
  if (flags.some((f) => f.kind === 'gap' && f.date === tradingDay)) {
    notes.push(
      `Trading day ${fmtIsoDateLong(tradingDay)} has a gap of an hour or more in its data. ` +
        'Research runs open no position on it; your orders are not affected.',
    )
  }
  if (flags.some((f) => f.kind === 'degraded' && f.date === utcDate)) {
    notes.push(`Databento marks ${fmtIsoDateLong(utcDate)} (UTC) as degraded: data may be missing or wrong.`)
  }
  return notes.length ? notes.join(' ') : null
}
