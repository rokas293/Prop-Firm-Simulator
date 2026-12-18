// The four numbers of the selected config. The gap is coloured only where the server's evidence rule is met.
import type { EvalLabConfigDetail } from '../api/types'
import { fmtCi, fmtDays, fmtGap, fmtRate } from '../passlab/views'
import { StatCard } from './ui'
import { PRIMARY_CI_KEY, labGapClass } from './views'

export default function SummaryCards({ detail: d, seeds, loading }: {
  detail: EvalLabConfigDetail | undefined
  seeds: number | undefined
  loading: boolean
}) {
  return (
    <div className="grid grid-cols-2 gap-4 xl:grid-cols-4" aria-busy={loading}>
      <StatCard
        label="Pass rate" value={d ? fmtRate(d.pass_rate) : null}
        note={d && `95% CI ${fmtRate(d.pass_rate_ci[0])} to ${fmtRate(d.pass_rate_ci[1])}`}
      />
      <StatCard
        label="Random entries" value={d ? fmtRate(d.null_pass_rate) : null}
        note={d && `${seeds ?? ''} seeds, ${fmtRate(d.null_seed_range[0])} to ${fmtRate(d.null_seed_range[1])}`}
      />
      <StatCard
        label="Gap to random" value={d ? fmtGap(d.gap) : null} tone={d ? labGapClass(d) : undefined}
        note={d && `95% CI ${fmtCi(d.gap_ci[PRIMARY_CI_KEY] ?? d.gap_ci.L60)} · ${d.evidence ? 'meets' : 'does not meet'} the evidence rule`}
      />
      <StatCard
        label="Days to pass" value={d ? fmtDays(d.to_pass.median_days) : null}
        note={d && `median · 90th percentile ${fmtDays(d.to_pass.p90_days)} · random ${fmtDays(d.null_to_pass.median_days)}`}
      />
    </div>
  )
}
