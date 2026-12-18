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
import { useUiStore } from '../state/uiStore'
import { LabHeatLegend, LabHeatmap, SampleAttemptChart } from './charts'
import EvalTicket from './EvalTicket'
import LabEmpty from './LabEmpty'
import LabShell from './LabShell'
import SummaryCards from './SummaryCards'
import { CaveatBar, CodeTag, FOCUS, Section, Segmented, StatusBadge } from './ui'
import {
  defaultTicket, describeRow, funnelBadge, ideaFor, labGapScale, labHeatGrid, latestResult, sliceChoices, sliceOf, specFromTicket,
  ticketFromSpec, ticketProblem, withSlice, PRIMARY_CI_KEY, type Ticket,
} from './views'

const SYMBOLS = ['MNQ', 'MES']
const DATA_VERSIONS = [2, 1]
const RANDOM_WORDS = {
  mean: 'Random entries', meanPerSeed: 'Random entries, mean per seed', perSeed: 'Random entries, per seed',
  column: 'Random', independent: 'Random, independent',
}
const NO_RESULT_CAVEAT = {
  short: 'In-sample only: a result here is optimistic until out-of-sample confirms.',
  full: 'In-sample only: a result here is optimistic until out-of-sample confirms. Every config you run counts toward a best-of-N, and the caveat with its numbers appears with the first result.',
}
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

/** The result's shape while it loads: the verdict, the four cards, the heat grid. */
function ResultSkeleton() {
  return (
    <div className="flex flex-col gap-6" data-testid="result-skeleton">
      <Skeleton className="h-16 max-w-[72ch]" />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28" />)}</div>
      <Skeleton className="h-72" />
    </div>
  )
}

export default function EvalLabPage() {
  const queryClient = useQueryClient()
  const strategies = useEvalLabStrategies()
  const ideas = useEvalLabIdeas()
  const resultLines = useEvalLabResults()
  const target = useUiStore((s) => s.labTarget)
  const consumeTarget = useUiStore((s) => s.consumeLabTarget)

  const [strategyId, setStrategyId] = useState<string | null>(null)
  const [symbol, setSymbol] = useState('MNQ')
  const [dataVersion, setDataVersion] = useState(2)
  useEffect(() => {
    if (!target) return
    setStrategyId(target.strategy)
    if (target.symbol) setSymbol(target.symbol)
    if (target.dataVersion) setDataVersion(target.dataVersion)
    consumeTarget()
  }, [target, consumeTarget])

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
  const emptyIdea = ideas.isLoading ? undefined : idea
  const meta = result.data?.meta
  const choices = sliceChoices(rows)
  const grid2d = selected ? labHeatGrid(rows, sliceOf(selected)) : null
  const caveat = result.data ? { short: result.data.caveat_short, full: result.data.caveat } : NO_RESULT_CAVEAT
  const d = detail.data

  const statusStrip = (
    <>
      <select aria-label="Strategy" value={strategy.id} onChange={(e) => setStrategyId(e.target.value)} className={SELECT}>
        {strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>
      <CodeTag code={strategy.code} />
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
      <CaveatBar short={caveat.short} full={caveat.full} />
      <div className="flex flex-col gap-6 p-6">
        {/* "Not evaluated yet" is said only once the list of results has arrived. */}
        {!viewId && resultLines.data && <LabEmpty strategyName={strategy.name} code={strategy.code} symbol={symbol} dataVersion={dataVersion} idea={emptyIdea} />}
        {!viewId && resultLines.isError && <EmptyState title="The list of results could not be read" hint={words(resultLines.error) ?? undefined} />}
        {((!viewId && resultLines.isLoading) || (viewId && result.isLoading)) && <ResultSkeleton />}
        {viewId && result.isError && <EmptyState title="These results could not be read" hint={words(result.error) ?? undefined} />}
        {viewId && result.data && (
          <>
            <div className="max-w-[72ch]" data-testid="headline">
              <h2 className="text-[20px] font-medium leading-[1.1] text-text">{result.data.verdict.title}</h2>
              <p className="mt-2 text-[13px] leading-[1.4] text-text">{result.data.verdict.detail}</p>
              {resultLines.data?.find((l) => l.job === viewId)?.current === false && (
                <p className="mt-2 text-xs leading-[1.4] text-[var(--color-warning-fg)]" data-testid="older-code">
                  These numbers were produced by an earlier version of the simulator code. Run evaluation plays the same spec again on the current code.
                </p>
              )}
            </div>

            <div>
              {selected && <p className="mb-2 text-xs text-text-muted" data-testid="cards-config">{describeRow(selected, strategy.sizing)}</p>}
              <SummaryCards detail={d} seeds={result.data.spec.seeds} loading={detail.isLoading} />
            </div>

            <Section
              title="Gap to random entries"
              note="The outlined cell is the config the cards describe. Click a cell to look at another."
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
                      options={choices.consistency.map((v) => ({ value: v, label: `${Math.round(v * 100)}% consistency` }))}
                      onChange={(v) => { const next = withSlice(rows, selected, { consistency: v }); if (next) setPicked({ job: viewId, id: next.id }) }}
                    />
                  )}
                </div>
              }
            >
              {grid2d && selected ? (
                <>
                  <LabHeatmap
                    grid={grid2d} sizing={strategy.sizing} scale={labGapScale(rows)} ciKey={PRIMARY_CI_KEY}
                    selectedId={selected.id} onSelect={(r) => setPicked({ job: viewId, id: r.id })}
                  />
                  <div className="mt-3"><LabHeatLegend scale={labGapScale(rows)} /></div>
                </>
              ) : <Skeleton className="h-48" />}
            </Section>

            <div className="grid gap-6 xl:grid-cols-2">
              <Section title="Accounts until a pass" note="Chance of at least one pass within k chained accounts.">
                {d ? <AccountsCurve detail={d} words={RANDOM_WORDS} /> : <Skeleton className="h-52" />}
              </Section>
              <Section title="Days to pass" note="Passed attempts, by the trading day they passed on.">
                {d ? <DaysToPass detail={d} words={RANDOM_WORDS} /> : <Skeleton className="h-52" />}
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
