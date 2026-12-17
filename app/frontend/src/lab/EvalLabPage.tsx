// The Eval Lab page: "would this strategy pass a Topstep $50K, and does it beat random entries at the same sizing?"
// Every number is the API's (results.json, the engine's own sample attempt); this page selects and lays out.
import { useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  useCancelEvalLabJob, useEvalLabConfig, useEvalLabGrid, useEvalLabIdeas, useEvalLabJob, useEvalLabPreview, useEvalLabResult,
  useEvalLabResults, useEvalLabSample, useEvalLabStrategies, useStartEvalLabJob,
} from '../api/hooks'
import { LabApiError } from '../api/client'
import type { EvalLabGridRow, EvalLabSpec } from '../api/types'
import EmptyState from '../components/EmptyState'
import Skeleton from '../components/Skeleton'
import { AccountsCurve, DaysToPass } from '../passlab/charts'
import { fmtCi, fmtDays, fmtGap, fmtRate } from '../passlab/views'
import { useUiStore } from '../state/uiStore'
import { LabHeatLegend, LabHeatmap, SampleAttemptChart } from './charts'
import EvalTicket from './EvalTicket'
import LabShell from './LabShell'
import { CaveatBar, FOCUS, Section, Segmented, StatCard, StatusBadge } from './ui'
import {
  defaultTicket, funnelBadge, ideaFor, labGapClass, labGapScale, labHeatGrid, latestResult, sizeLabel, sizeOf, sliceChoices, sliceOf, specFromTicket,
  ticketFromSpec, ticketProblem, withSlice, PRIMARY_CI_KEY, type Ticket,
} from './views'

const SYMBOLS = ['MNQ', 'MES']
const DATA_VERSIONS = [2, 1]
const NO_RESULT_CAVEAT =
  'In-sample only: a result here is optimistic until out-of-sample confirms. Every config you run counts toward a best-of-N, and the caveat with its numbers appears with the first result.'
const SELECT = `h-8 rounded-full bg-surface-2 px-3 text-xs text-text hover:bg-surface-2-hover ${FOCUS}`

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), ms)
    return () => clearTimeout(id)
  }, [value, ms])
  return debounced
}

const words = (error: unknown): string | null =>
  error === null || error === undefined ? null : error instanceof LabApiError ? error.message : error instanceof Error ? error.message : String(error)

export default function EvalLabPage() {
  const queryClient = useQueryClient()
  const strategies = useEvalLabStrategies()
  const ideas = useEvalLabIdeas()
  const resultLines = useEvalLabResults()
  const wantedStrategy = useUiStore((s) => s.labStrategyId)
  const consumeStrategy = useUiStore((s) => s.consumeLabStrategy)

  const [strategyId, setStrategyId] = useState<string | null>(null)
  const [symbol, setSymbol] = useState('MNQ')
  const [dataVersion, setDataVersion] = useState(2)
  useEffect(() => {
    if (wantedStrategy) {
      setStrategyId(wantedStrategy)
      consumeStrategy()
    }
  }, [wantedStrategy, consumeStrategy])

  // Open on a strategy that has a result, so the page starts with something to read.
  const withResults = strategies.data?.find((s) => resultLines.data?.some((l) => l.spec.strategy === s.id))
  const strategy = strategies.data?.find((s) => s.id === strategyId) ?? withResults ?? strategies.data?.[0] ?? null
  const key = `${strategy?.id}|${symbol}|${dataVersion}`
  const latest = strategy && resultLines.data ? latestResult(resultLines.data, strategy.id, symbol, dataVersion) : null

  // ---- the ticket: what the last result ran, until you change it ----
  const [edits, setEdits] = useState<Record<string, Ticket>>({})
  const base = useMemo<Ticket | null>(
    () => (strategy ? (latest ? ticketFromSpec(strategy, latest.spec as unknown as EvalLabSpec) : defaultTicket(strategy)) : null),
    [strategy, latest],
  )
  const ticket = edits[key] ?? base
  const spec = strategy && ticket && ticketProblem(strategy, ticket) === null ? specFromTicket(strategy, symbol, dataVersion, ticket) : null
  const debouncedSpec = useDebounced(spec, 300)
  const preview = useEvalLabPreview(debouncedSpec)

  // ---- running ----
  const [startedId, setStartedId] = useState<string | null>(null)
  const start = useStartEvalLabJob()
  const cancel = useCancelEvalLabJob()
  const activeByPreview = preview.data && (preview.data.status === 'running' || preview.data.status === 'queued') ? preview.data.job_id : null
  const trackedId = startedId ?? activeByPreview
  const job = useEvalLabJob(trackedId)
  const jobForSpec = job.data && preview.data && job.data.id === preview.data.job_id ? job.data : undefined

  const [viewed, setViewed] = useState<{ key: string; job: string } | null>(null)
  const finishedId = job.data?.status === 'done' ? job.data.id : null
  useEffect(() => {
    if (finishedId) {
      void queryClient.invalidateQueries({ queryKey: ['eval-lab'] })
      setViewed({ key, job: finishedId })
    }
    // key is read only to label which strategy the finished job belongs to
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finishedId, queryClient])

  const viewId = viewed && viewed.key === key ? viewed.job : latest?.job ?? null
  const result = useEvalLabResult(viewId)
  const grid = useEvalLabGrid(viewId)

  const [picked, setPicked] = useState<{ job: string | null; id: string } | null>(null)
  const rows: EvalLabGridRow[] = useMemo(() => grid.data ?? [], [grid.data])
  const selected = useMemo(() => {
    const want = picked && picked.job === viewId ? picked.id : result.data?.top[0]?.id
    return rows.find((r) => r.id === want) ?? rows[0] ?? null
  }, [rows, picked, viewId, result.data])
  const detail = useEvalLabConfig(viewId, selected?.id ?? null)

  const [outcome, setOutcome] = useState<'passed' | 'failed'>('passed')
  const sampleStart = detail.data?.sample_start
  const shownOutcome = sampleStart && !sampleStart[outcome] && sampleStart[outcome === 'passed' ? 'failed' : 'passed'] ? (outcome === 'passed' ? 'failed' : 'passed') : outcome
  const sample = useEvalLabSample(viewId, sampleStart?.[shownOutcome] ? selected?.id ?? null : null, shownOutcome)

  const run = () => {
    if (!spec || !preview.data) return
    if (preview.data.cached) {
      setViewed({ key, job: preview.data.job_id })
      return
    }
    start.mutate(spec, { onSuccess: (r) => setStartedId(r.id) })
  }

  // ---- states before there is anything to show ----
  const unavailable = words(strategies.error)
  if (strategies.isError) {
    return (
      <LabShell page="eval" title="Eval Lab">
        <EmptyState title="The Eval Lab is not available" hint={unavailable ?? undefined} />
      </LabShell>
    )
  }
  if (!strategy || !ticket) {
    return (
      <LabShell page="eval" title="Eval Lab">
        <div className="p-6"><Skeleton className="h-24" /></div>
      </LabShell>
    )
  }

  const idea = ideas.data ? ideaFor(ideas.data, strategy.id) : null
  const meta = result.data?.meta
  const primaryKey = PRIMARY_CI_KEY
  const choices = sliceChoices(rows)
  const grid2d = selected ? labHeatGrid(rows, sliceOf(selected)) : null
  const caveat = result.data?.caveat ?? NO_RESULT_CAVEAT
  const d = detail.data

  const statusStrip = (
    <>
      <select aria-label="Strategy" value={strategy.id} onChange={(e) => setStrategyId(e.target.value)} className={SELECT}>
        {strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
      </select>
      <select aria-label="Instrument" value={symbol} onChange={(e) => setSymbol(e.target.value)} className={SELECT}>
        {SYMBOLS.map((s) => <option key={s} value={s}>{s}</option>)}
      </select>
      <select aria-label="Data version" value={dataVersion} onChange={(e) => setDataVersion(Number(e.target.value))} className={SELECT}>
        {DATA_VERSIONS.map((v) => <option key={v} value={v}>Data v{v}</option>)}
      </select>
      <span className="inline-flex h-6 items-center rounded-full bg-surface-2 px-3 text-xs text-text-muted" title="This page has no out-of-sample option: only data the strategy was built on is ever read.">
        In-sample only{meta ? ` · ${meta.first_start} to ${meta.last_start}` : ''}
      </span>
      <StatusBadge badge={funnelBadge(idea)} title={idea?.kill_reason ?? undefined} />
    </>
  )

  const ticketPanel = (
    <EvalTicket
      strategy={strategy} symbol={symbol} dataVersion={dataVersion} ticket={ticket}
      onChange={(t) => setEdits((e) => ({ ...e, [key]: t }))}
      preview={preview.data} previewError={words(preview.error)}
      job={jobForSpec} starting={start.isPending} startError={words(start.error)}
      onRun={run} onCancel={() => trackedId && cancel.mutate(trackedId)}
    />
  )

  return (
    <LabShell page="eval" title="Eval Lab" status={statusStrip} ticket={ticketPanel}>
      <CaveatBar text={caveat} />
      <div className="flex flex-col gap-6 p-6">
        {!viewId && (
          <EmptyState
            title={`No results yet for ${strategy.id} on ${symbol}, data v${dataVersion}`}
            hint="Choose the sizes and targets in the ticket and press Run evaluation. Each config is simulated under the Topstep rules and set against random entries at the same sizing."
          />
        )}
        {viewId && result.isError && <EmptyState title="These results could not be read" hint={words(result.error) ?? undefined} />}
        {viewId && result.data && (
          <>
            <div className="max-w-[72ch]">
              <p className="text-[13px] leading-[1.4] text-text" data-testid="headline">{result.data.headline}</p>
              {resultLines.data?.find((l) => l.job === viewId)?.current === false && (
                <p className="mt-2 text-xs leading-[1.4] text-[var(--color-warning-fg)]" data-testid="older-code">
                  These numbers were produced by an earlier version of the simulator code. Run evaluation plays the same spec again on the current code.
                </p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-4 xl:grid-cols-4" aria-busy={detail.isLoading}>
              <StatCard
                label="Pass rate" value={d ? fmtRate(d.pass_rate) : null}
                note={d && `95% CI ${fmtRate(d.pass_rate_ci[0])} to ${fmtRate(d.pass_rate_ci[1])}`}
              />
              <StatCard
                label="Random entries" value={d ? fmtRate(d.null_pass_rate) : null}
                note={d && `${result.data.spec.seeds ?? ''} seeds, ${fmtRate(d.null_seed_range[0])} to ${fmtRate(d.null_seed_range[1])}`}
              />
              <StatCard
                label="Gap to random" value={d ? fmtGap(d.gap) : null} tone={d ? labGapClass(d) : undefined}
                note={d && `95% CI ${fmtCi(d.gap_ci[primaryKey] ?? d.gap_ci.L60)} · ${d.evidence ? 'meets' : 'does not meet'} the evidence rule`}
              />
              <StatCard
                label="Days to pass" value={d ? fmtDays(d.to_pass.median_days) : null}
                note={d && `median · 90th percentile ${fmtDays(d.to_pass.p90_days)} · random ${fmtDays(d.null_to_pass.median_days)}`}
              />
            </div>

            <Section
              title="Gap to random entries"
              note={selected ? `Selected: ${sizeLabel(strategy.sizing, sizeOf(selected))}, ${selected.target_r === null ? 'no target' : `${selected.target_r}R target`}. Click a cell to look at that config.` : undefined}
              actions={
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {choices.dll_on.length > 1 && selected && (
                    <Segmented
                      label="Daily loss limit" value={selected.dll_on}
                      options={choices.dll_on.map((v) => ({ value: v, label: v ? 'DLL on' : 'DLL off' }))}
                      onChange={(v) => { const next = withSlice(rows, selected, { dll_on: v }); if (next) setPicked({ job: viewId, id: next.id }) }}
                    />
                  )}
                  {choices.consistency.length > 1 && selected && (
                    <Segmented
                      label="Consistency rule" value={selected.consistency}
                      options={choices.consistency.map((v) => ({ value: v, label: `${Math.round(v * 100)}%` }))}
                      onChange={(v) => { const next = withSlice(rows, selected, { consistency: v }); if (next) setPicked({ job: viewId, id: next.id }) }}
                    />
                  )}
                </div>
              }
            >
              {grid2d && selected ? (
                <>
                  <LabHeatmap
                    grid={grid2d} sizing={strategy.sizing} scale={labGapScale(rows)} ciKey={primaryKey}
                    selectedId={selected.id} onSelect={(r) => setPicked({ job: viewId, id: r.id })}
                  />
                  <div className="mt-3"><LabHeatLegend scale={labGapScale(rows)} /></div>
                </>
              ) : <Skeleton className="h-48" />}
            </Section>

            <div className="grid gap-6 xl:grid-cols-2">
              <Section title="Accounts until a pass" note="Chance of at least one pass within k chained accounts.">
                {d ? <AccountsCurve detail={d} /> : <Skeleton className="h-52" />}
              </Section>
              <Section title="Days to pass" note="Passed attempts, by the trading day they passed on.">
                {d ? <DaysToPass detail={d} /> : <Skeleton className="h-52" />}
              </Section>
            </div>

            <Section
              title="One attempt, day by day"
              note="The engine plays the median attempt again; the balance is set against the trailing loss limit."
              actions={
                <Segmented
                  label="Which attempt" value={shownOutcome}
                  options={[
                    { value: 'passed' as const, label: 'Passed' },
                    { value: 'failed' as const, label: 'Failed' },
                  ].filter((o) => !sampleStart || sampleStart[o.value])}
                  onChange={setOutcome}
                />
              }
            >
              {sampleStart && !sampleStart.passed && !sampleStart.failed && <p className="text-xs text-text-muted">This config has no passed or failed attempt to show.</p>}
              {sample.isFetching && !sample.data && <div><Skeleton className="h-64" /><p className="mt-2 text-xs text-text-muted">Replaying one attempt through the engine…</p></div>}
              {sample.isError && <p className="text-xs text-text-muted">{words(sample.error)}</p>}
              {sample.data && <SampleAttemptChart sample={sample.data} />}
            </Section>
          </>
        )}
      </div>
    </LabShell>
  )
}
