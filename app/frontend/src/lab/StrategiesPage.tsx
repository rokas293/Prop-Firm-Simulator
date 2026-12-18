// Every idea and where it stands in the funnel: rules, why it died or survived, and its latest Eval Lab numbers.
// The words are the idea registry's (propbt/config/ideas.yaml), the numbers are the API's; this page only lays them out.
import { useEvalLabIdeas, useEvalLabStrategies } from '../api/hooks'
import type { EvalLabIdea, EvalLabStrategy } from '../api/types'
import { Fragment } from 'react'
import EmptyState from '../components/EmptyState'
import Skeleton from '../components/Skeleton'
import { fmtCi, fmtGap, fmtRate } from '../passlab/views'
import { useUiStore, type LabTarget } from '../state/uiStore'
import LabShell from './LabShell'
import { CaveatBar, CodeTag, FOCUS, MICRO, StatusBadge } from './ui'
import { PRIMARY_CI_KEY, describeRow, funnelBadge, funnelSteps, groupIdeas, labGapClass } from './views'

const OPEN = `h-7 shrink-0 whitespace-nowrap rounded-full px-3 text-xs text-text ring-1 ring-inset ring-border transition-colors duration-150 motion-reduce:transition-none hover:bg-surface-2-hover active:bg-border ${FOCUS}`
const HEAD = `py-2 pr-4 align-bottom ${MICRO}`
const CELL = 'py-2 pr-4 align-top'
const NUMBER = `${CELL} text-right tabular-nums`

const BAR = { passed: 'bg-text-muted/60', current: 'bg-accent', killed: 'bg-text', ahead: 'bg-border' }

function FunnelTrack({ idea }: { idea: EvalLabIdea }) {
  const steps = funnelSteps(idea)
  if (!steps.length) return null
  return (
    <ol aria-label="Funnel stage" className="grid max-w-[640px] grid-cols-6 gap-1">
      {steps.map((s) => (
        <li key={s.stage} aria-current={s.state === 'current' || s.state === 'killed' ? 'step' : undefined}>
          <div className={`h-1 rounded-full ${BAR[s.state]}`} />
          <div className={`mt-1 text-[11px] leading-[1.4] ${s.state === 'current' || s.state === 'killed' ? 'font-medium text-text' : 'text-text-muted'}`}>
            {s.label}
            {s.state === 'killed' && <span className="block font-normal text-text-muted">Killed here</span>}
          </div>
        </li>
      ))}
    </ol>
  )
}

/** E2's headline numbers: the highest raw pass rate per instrument, next to random entries at the same sizing. */
function PassLab({ idea }: { idea: EvalLabIdea }) {
  const rows = idea.pass_lab ?? []
  return (
    <div>
      {/* One line when every market's caveat reads the same. */}
      <div className="mb-2 flex flex-col gap-1">
        {rows.filter((r, i) => rows.findIndex((o) => o.caveat_short === r.caveat_short) === i).map((r) => (
          <CaveatBar key={r.symbol} inline full={r.caveat} short={r.caveat_short} />
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs text-text">
          <caption className="sr-only">Pass Lab result per market for {idea.name}: the highest raw pass rate against random entries</caption>
          <thead>
            <tr className="border-b border-border text-left">
              <th scope="col" className={HEAD}>Market</th>
              <th scope="col" className={HEAD}>Best raw pass rate</th>
              <th scope="col" className={`${HEAD} text-right`}>Pass rate</th>
              <th scope="col" className={`${HEAD} text-right`}>Random</th>
              <th scope="col" className={`${HEAD} text-right`}>Gap (95% CI)</th>
              <th scope="col" className={`${HEAD} text-right`}>Tried</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const ci = r.best.gap_ci[PRIMARY_CI_KEY]
              return (
                <tr key={r.symbol}>
                  <td className={CELL}>
                    <div className="whitespace-nowrap">{r.symbol} · data v{r.data_version}</div>
                    <div className="whitespace-nowrap text-[11px] tabular-nums text-text-muted">In-sample {r.first_start} to {r.last_start}</div>
                  </td>
                  <td className={CELL}>{describeRow(r.best, 'risk')}</td>
                  <td className={NUMBER}>{fmtRate(r.best.pass_rate)}</td>
                  <td className={NUMBER}>{fmtRate(r.best.null_pass_rate)}</td>
                  <td className={NUMBER}>
                    <div className={labGapClass(r.best)}>{fmtGap(r.best.gap)}</div>
                    {ci && <div className="whitespace-nowrap text-[11px] text-text-muted">{fmtCi(ci)}</div>}
                  </td>
                  <td className={NUMBER}>{r.n_configs.toLocaleString('en-US')}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {rows[0] && <p className="max-w-[84ch] text-xs leading-[1.4] text-text-muted">{rows[0].headline}</p>}
    </div>
  )
}

function Results({ idea, onOpen }: { idea: EvalLabIdea; onOpen: ((target: LabTarget) => void) | null }) {
  return (
    <div>
      {/* The best-of-N caveat comes before the numbers it qualifies, one for each result. */}
      <div className="mb-2 flex flex-col gap-1">
        {idea.results.map((r) => (
          <CaveatBar
            key={r.job} inline full={r.caveat}
            short={idea.results.length > 1 ? `${r.symbol} · data v${r.data_version}: ${r.caveat_short}` : r.caveat_short}
          />
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs text-text">
          <caption className="sr-only">Latest Eval Lab result per market for {idea.name}: the best config against random entries</caption>
          <thead>
            <tr className="border-b border-border text-left">
              <th scope="col" className={HEAD}>Market</th>
              <th scope="col" className={HEAD}>Verdict</th>
              <th scope="col" className={HEAD}>Best config</th>
              <th scope="col" className={`${HEAD} text-right`}>Pass rate</th>
              <th scope="col" className={`${HEAD} text-right`}>Random</th>
              <th scope="col" className={`${HEAD} text-right`}>Gap (95% CI)</th>
              <th scope="col" className={`${HEAD} text-right`}>Tried</th>
              <th scope="col" className="py-2"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {idea.results.map((r) => {
              const ci = r.best.gap_ci[PRIMARY_CI_KEY]
              return (
                <Fragment key={r.job}>
                <tr>
                  <td className={CELL}>
                    <div className="whitespace-nowrap">{r.symbol} · data v{r.data_version}</div>
                    <div className="whitespace-nowrap text-[11px] tabular-nums text-text-muted">In-sample {r.first_start} to {r.last_start}</div>
                    {!r.current && <div className="text-[11px] text-[var(--color-warning-fg)]">Older simulator code</div>}
                  </td>
                  <td className={`${CELL} whitespace-nowrap font-medium`}>{r.verdict.title}</td>
                  <td className={CELL}>{describeRow(r.best, r.best.risk_usd === null ? 'contracts' : 'risk')}</td>
                  <td className={NUMBER}>{fmtRate(r.best.pass_rate)}</td>
                  <td className={NUMBER}>{fmtRate(r.best.null_pass_rate)}</td>
                  <td className={NUMBER}>
                    <div className={labGapClass(r.best)}>{fmtGap(r.best.gap)}</div>
                    {ci && <div className="whitespace-nowrap text-[11px] text-text-muted">{fmtCi(ci)}</div>}
                  </td>
                  <td className={NUMBER}>{r.n_configs.toLocaleString('en-US')}</td>
                  <td className="py-2 text-right align-top">
                    {onOpen && (
                      <button type="button" className={OPEN} onClick={() => onOpen({ strategy: r.strategy, symbol: r.symbol, dataVersion: r.data_version })}>
                        Open in Eval Lab
                      </button>
                    )}
                  </td>
                </tr>
                <tr>
                  <td colSpan={8} className="max-w-[84ch] pb-2 text-xs leading-[1.4] text-text-muted">{r.verdict.detail}</td>
                </tr>
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function IdeaCard({ idea, strategies, onOpen }: {
  idea: EvalLabIdea
  strategies: readonly EvalLabStrategy[]
  /** null when this server cannot run the Eval Lab */
  onOpen: ((target: LabTarget) => void) | null
}) {
  // An idea can be listed before it is coded: then there is nothing to open and nothing measured.
  const coded = strategies.find((s) => idea.strategies.includes(s.id))
  return (
    <article className="lab-card min-w-0 p-4" aria-label={idea.name}>
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h3 className="text-[16px] font-medium leading-[1.4] text-text">{idea.name}</h3>
          <CodeTag code={idea.code} />
          <StatusBadge badge={funnelBadge(idea)} />
          {coded?.symbol && <span className="text-xs tabular-nums text-text-muted">{coded.symbol} · data v{coded.data_version}</span>}
        </div>
        {onOpen && coded && idea.results.length === 0 && (
          <button
            type="button" className={OPEN}
            onClick={() => onOpen({ strategy: coded.id, symbol: coded.symbol ?? undefined, dataVersion: coded.data_version ?? undefined })}
          >
            Open in Eval Lab
          </button>
        )}
      </div>
      <div className="mt-3 flex flex-col gap-3">
        <FunnelTrack idea={idea} />
        <div className="max-w-[84ch] text-[13px] leading-[1.4]">
          <p className="text-text">{idea.rules}</p>
          {idea.kill_reason && <p className="mt-2 text-text-muted">Why it was killed: {idea.kill_reason}</p>}
        </div>
        {(idea.pass_lab?.length ?? 0) > 0 && <PassLab idea={idea} />}
        {idea.from_pass_lab && !idea.pass_lab?.length && (
          <p className="text-xs text-text-muted">The E2 results file is not on this server, so its numbers are not shown.</p>
        )}
        {idea.results.length > 0 && <Results idea={idea} onOpen={onOpen} />}
        {idea.results.length === 0 && !idea.from_pass_lab && idea.strategies.length > 0 && onOpen && (
          <p className="text-xs text-text-muted">
            {idea.status === 'killed' ? 'No saved Eval Lab run to show: the reason it was closed is above.' : 'Not run in the Eval Lab yet.'}
          </p>
        )}
      </div>
    </article>
  )
}

/** Ideas not tested yet, one line each and last on the page. Words they all share are said once. */
export function Backlog({ ideas }: { ideas: readonly EvalLabIdea[] }) {
  const shared = ideas.every((i) => i.rules === ideas[0].rules) ? ideas[0].rules : null
  return (
    <div className="lab-card px-4 py-2">
      {shared && <p className="py-2 text-xs leading-[1.4] text-text-muted">{shared}</p>}
      <ul>
        {ideas.map((idea) => (
          <li key={idea.id} className="flex flex-wrap items-baseline gap-x-4 gap-y-1 py-2">
            <h3 className="w-60 shrink-0 text-[13px] font-medium text-text">{idea.name}</h3>
            {!shared && <p className="min-w-[240px] flex-1 text-xs leading-[1.4] text-text-muted">{idea.rules}</p>}
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function StrategiesPage() {
  const ideas = useEvalLabIdeas()
  const strategies = useEvalLabStrategies()
  const openInEvalLab = useUiStore((s) => s.openInEvalLab)
  const onOpen = strategies.isError ? null : openInEvalLab

  const status = (
    <span className="inline-flex h-6 items-center rounded-full bg-surface-2 px-3 text-xs text-text-muted">In-sample results only</span>
  )

  return (
    <LabShell page="strategies" title="Strategies" status={status}>
      <div className="flex flex-col gap-6 p-6">
        <div className="max-w-[72ch]">
          <h2 className="text-[20px] font-medium leading-[1.1] text-text">Every idea and where it stands</h2>
          <p className="mt-2 text-[13px] leading-[1.4] text-text">
            An idea is written down before it is tested, and stays listed after it dies. A pass rate is always shown next to random entries at the same sizing.
          </p>
          {strategies.isError && (
            <p className="mt-2 text-xs text-[var(--color-warning-fg)]">The Eval Lab is not available on this server, so no results are shown.</p>
          )}
        </div>
        {ideas.isLoading && [0, 1, 2].map((i) => <Skeleton key={i} className="h-40" />)}
        {ideas.isError && <EmptyState title="The ideas could not be read" hint={ideas.error instanceof Error ? ideas.error.message : undefined} />}
        {ideas.data && groupIdeas(ideas.data).map((group) => (
          <section key={group.key} aria-label={group.title} className="flex flex-col gap-3">
            <h2 className={MICRO}>{group.title} · {group.ideas.length}</h2>
            {group.key === 'backlog'
              ? <Backlog ideas={group.ideas} />
              : group.ideas.map((idea) => <IdeaCard key={idea.id} idea={idea} strategies={strategies.data ?? []} onOpen={onOpen} />)}
          </section>
        ))}
      </div>
    </LabShell>
  )
}
