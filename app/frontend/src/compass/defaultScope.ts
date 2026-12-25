import type { StatsScope } from '../api/hooks'

// The scope a run's numbers open on: in-sample, unless the whole run is out-of-sample.
export function defaultScope(run: { date_from: string; is_oos_split_date?: string | null } | undefined): StatsScope {
  const split = run?.is_oos_split_date
  return split && run.date_from >= split ? 'oos' : 'is'
}
