// G11b: the compare is a background job. The copy for what it will cost before it starts and for
// where it is while it runs. Pure, so it is tested without a chart or a server.

// A duration people can plan around: "under a minute", "about 4 min", "about 1 h 05 min".
export function fmtDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return ''
  if (seconds < 45) return 'under a minute'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `about ${minutes} min`
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  return `about ${h} h ${String(m).padStart(2, '0')} min`
}

// "2 years", "3 months", "12 days": the span a window covers, in the largest sensible unit.
export function fmtSpan(days: number): string {
  if (days >= 365) {
    const y = Math.round((days / 365) * 10) / 10
    return `${y >= 10 ? Math.round(y) : y} ${y === 1 ? 'year' : 'years'}`
  }
  if (days >= 60) return `${Math.round(days / 30)} months`
  const d = Math.max(1, Math.round(days))
  return `${d} ${d === 1 ? 'day' : 'days'}`
}

export function estimateLine(e: { window_days: number; variants: number; est_seconds: number; basis: string }): string {
  const base = `${e.variants} configs over ${fmtSpan(e.window_days)}: ${fmtDuration(e.est_seconds)}`
  return e.basis === 'measured' ? base : `${base} (a first guess; it is timed after the first run)`
}

export function progressLine(j: { variants: number; run_index: number; run_label: string | null; fraction: number; eta_seconds: number | null }): string {
  const which =
    j.variants > 1
      ? `Config ${Math.min(j.run_index + 1, j.variants)} of ${j.variants}${j.run_label ? ` · ${j.run_label}` : ''}`
      : (j.run_label ?? 'Running')
  const pct = `${Math.floor(j.fraction * 100)}%`
  return j.eta_seconds !== null ? `${which} · ${pct} · ${fmtDuration(j.eta_seconds)} left` : `${which} · ${pct}`
}
