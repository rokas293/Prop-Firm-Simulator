// FXR_V2_SPEC.md section 8 (G10b): "Compare. Run the same session window with different strategy
// configs and compare results on the Analytics page."
//
// The engine runs each config offline over the session's window (first bar to the replay's
// cursor: a compare never shows bars the replay has not); this card edits the configs, lays the
// engine's per-run equity and stats side by side, and opens any run as a replay session. It
// computes nothing itself.
import { X } from 'lucide-react'
import ConventionNotice from '../components/ConventionNotice'
import { CURRENT_ENGINE_CONVENTION, conventionOf, staleConventionNotice } from './engineConvention'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import {
  useAutopilotConfigs,
  useBtSession,
  useCancelCompare,
  useCompareEstimate,
  useCompareJobs,
  useCompares,
  useOpenCompareRun,
  useStartCompare,
} from '../api/hooks'
import type { CompareResult, CompareRun } from '../api/types'
import { AXIS_LINE_STYLE, AXIS_TICK_STYLE, TOOLTIP_CONTENT_STYLE } from '../chart/rechartsTheme'
import Skeleton from '../components/Skeleton'
import { fmtPct, fmtUsd, fmtUsdWhole } from '../format'
import { COMPARE_B_COLOR, COMPARE_C_COLOR, COMPARE_D_COLOR, useThemeStore } from '../state/themeStore'
import { useUiStore } from '../state/uiStore'
import { fmtEtLongDateTime, fmtEtShort } from '../timeFormat'
import { estimateLine, progressLine } from './compareJob'
import {
  MAX_VARIANTS,
  MIN_VARIANTS,
  VERDICT_LABEL,
  blankRow,
  mergeEquity,
  overridesSummary,
  rowIssue,
  rowsToRequest,
  type Tri,
  type VariantRow,
} from './compare'

const BTN =
  'h-7 rounded px-3 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg disabled:cursor-not-allowed disabled:opacity-50'

const TRI_LABEL: Record<Tri, string> = { base: 'As stored', on: 'On', off: 'Off' }

function useRunColors(): string[] {
  const accent = useThemeStore((s) => s.colors.accent)
  // Categorical and muted (DESIGN_LANGUAGE.md section 2: compare colours are the one exception).
  return [accent, COMPARE_B_COLOR, COMPARE_C_COLOR, COMPARE_D_COLOR]
}

export default function RunCompareCard({ sessionId }: { sessionId: string }) {
  const { data: configs } = useAutopilotConfigs()
  const { data: stored } = useCompares(sessionId)
  // The convention the engine runs under for this session: its Autopilot run's own, else the current one.
  const { data: sessionDetail } = useBtSession(sessionId)
  const runConvention = sessionDetail?.autopilot?.convention ?? CURRENT_ENGINE_CONVENTION
  const start = useStartCompare()
  const cancel = useCancelCompare()
  const open = useOpenCompareRun()
  const queryClient = useQueryClient()
  const { data: jobs } = useCompareJobs(sessionId)
  const active = jobs?.find((j) => j.status === 'running') ?? null
  const selectSession = useUiStore((s) => s.selectSession)
  const runnable = useMemo(() => (configs ?? []).filter((c) => c.supported), [configs])

  const [rows, setRows] = useState<VariantRow[]>([])
  const [nextId, setNextId] = useState(3)
  const [pickedId, setPickedId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Start with two rows on the first runnable config, once the configs are known.
  useEffect(() => {
    if (rows.length === 0 && runnable.length > 0) {
      setRows([blankRow(1, runnable[0].id, 'Baseline'), blankRow(2, runnable[0].id, '')])
    }
  }, [runnable, rows.length])
  // A different session starts from a fresh editor and its own stored results.
  useEffect(() => {
    setPickedId(null)
    setError(null)
    setNotice(null)
    handledJob.current = undefined
  }, [sessionId])

  const result: CompareResult | null = (pickedId ? stored?.find((c) => c.id === pickedId) : stored?.[0]) ?? null
  const issues = rows.map(rowIssue)
  const editorValid = rows.length >= MIN_VARIANTS && issues.every((i) => i === null)
  const running = start.isPending || active !== null
  // What it would cost, shown BEFORE it starts (and the engine's own refusal, if it would refuse).
  const estimate = useCompareEstimate(sessionId, editorValid && !running ? rowsToRequest(rows) : null)
  const canRun = editorValid && !running && !estimate.isError
  const [notice, setNotice] = useState<string | null>(null)

  // A job that finishes while this card is open selects its result; one that was already
  // finished when the card opened is history, not news.
  const handledJob = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    if (!jobs) return
    const newest = jobs.find((j) => j.status !== 'running') ?? null
    if (handledJob.current === undefined) {
      handledJob.current = newest?.id ?? null
      return
    }
    if (!newest || newest.id === handledJob.current) return
    handledJob.current = newest.id
    if (newest.status === 'done' && newest.compare_id) {
      void queryClient.invalidateQueries({ queryKey: ['bt-session-compares', sessionId] })
      setPickedId(newest.compare_id)
    } else if (newest.status === 'failed') {
      setError(newest.error ?? 'The compare failed.')
    } else if (newest.status === 'cancelled') {
      setNotice('Compare cancelled. Nothing was saved.')
    }
  }, [jobs, queryClient, sessionId])

  const update = (id: number, patch: Partial<VariantRow>) =>
    setRows((rs) => rs.map((r) => (r.id === id ? { ...r, ...patch } : r)))

  const onRun = () => {
    setError(null)
    setNotice(null)
    start.mutate({ sessionId, body: rowsToRequest(rows) }, { onError: (e) => setError(e instanceof Error ? e.message : String(e)) })
  }

  const onWatch = (r: CompareRun) => {
    if (!result) return
    setError(null)
    open.mutate(
      { sessionId, compareId: result.id, key: r.key },
      {
        onSuccess: (session) => selectSession(session.id),
        onError: (e) => setError(e instanceof Error ? e.message : String(e)),
      },
    )
  }

  return (
    <div className="flex flex-col gap-6" data-testid="run-compare">
      <div className="flex flex-col gap-2">
        <div className="overflow-x-auto">
        <div className="grid min-w-[1032px] grid-cols-[minmax(120px,1.2fr)_minmax(140px,1.4fr)_96px_80px_96px_96px_80px_96px_128px_28px] items-end gap-x-2 gap-y-1">
          <span />
          <span />
          <span className="micro-label col-span-3 text-text">Continuation leg</span>
          <span className="micro-label col-span-4 text-text">Mean reversion leg</span>
          <span />
          {['Name', 'Config', 'Leg', 'Stop pt', 'RR', 'Leg', 'Stop pt', 'RR', 'Mode', ''].map((h, i) => (
            <span key={`${h}-${i}`} className="micro-label">
              {h}
            </span>
          ))}
          {rows.map((r, i) => (
            <VariantEditorRow
              key={r.id}
              row={r}
              index={i}
              configs={runnable.map((c) => ({ id: c.id, label: c.label }))}
              canRemove={rows.length > MIN_VARIANTS}
              issue={issues[i]}
              onChange={(patch) => update(r.id, patch)}
              onRemove={() => setRows((rs) => rs.filter((x) => x.id !== r.id))}
            />
          ))}
        </div>
        </div>
        {issues.find((i) => i !== null) && (
          <p className="text-xs text-text" role="alert">
            {`Config ${String.fromCharCode(65 + issues.findIndex((i) => i !== null))}: ${issues.find((i) => i !== null)}`}
          </p>
        )}
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={!canRun}
            onClick={onRun}
            className={`${BTN} propbt-btn-primary`}
          >
            {running ? 'Running…' : 'Run compare'}
          </button>
          {active && (
            <button
              type="button"
              disabled={cancel.isPending}
              onClick={() => cancel.mutate({ sessionId, jobId: active.id })}
              className={`${BTN} text-text-muted hover:bg-surface-2 hover:text-text active:bg-surface-2-hover`}
            >
              Cancel
            </button>
          )}
          <button
            type="button"
            disabled={rows.length >= MAX_VARIANTS || runnable.length === 0}
            title={rows.length >= MAX_VARIANTS ? 'Up to 4 configs' : undefined}
            onClick={() => {
              setRows((rs) => [...rs, blankRow(nextId, runnable[0].id, '')])
              setNextId((n) => n + 1)
            }}
            className={`${BTN} text-text-muted hover:bg-surface-2 hover:text-text`}
          >
            Add config
          </button>
          {stored && stored.length > 1 && (
            <label className="ml-auto flex items-center gap-2 text-xs text-text-muted">
              Earlier runs
              <select
                aria-label="Earlier compares"
                value={result?.id ?? ''}
                onChange={(e) => setPickedId(e.target.value)}
                className="propbt-input max-w-56"
              >
                {stored.map((c) => (
                  <option key={c.id} value={c.id}>
                    {fmtEtLongDateTime(c.window.end)} · {c.runs.length} configs
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        {!running && estimate.data && (
          <p className="text-xs text-text-muted" data-testid="compare-estimate">
            {estimateLine(estimate.data)}
          </p>
        )}
        {!running && estimate.isError && (
          <p className="text-xs text-text" role="alert">
            {estimate.error instanceof Error ? estimate.error.message : String(estimate.error)}
          </p>
        )}
        {notice && !running && <p className="text-xs text-text-muted">{notice}</p>}
        {error && (
          <p className="text-xs text-text" role="alert">
            {error}
          </p>
        )}
      </div>

      {active ? (
        <div className="flex flex-col gap-2" data-testid="compare-progress">
          <div
            role="progressbar"
            aria-label="Compare progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.floor(active.fraction * 100)}
            className="h-1 w-full overflow-hidden rounded bg-surface-2"
          >
            <div className="h-full bg-text-muted transition-[width] duration-200" style={{ width: `${Math.max(1, active.fraction * 100)}%` }} />
          </div>
          <p className="text-xs tabular-nums text-text-muted" aria-live="polite">
            {progressLine(active)}
          </p>
        </div>
      ) : start.isPending ? (
        <Skeleton className="h-[240px]" />
      ) : result ? (
        <>
          <ConventionNotice
            message={
              staleConventionNotice(result.engine_convention, 'This comparison') ??
              (conventionOf(runConvention) !== conventionOf(result.engine_convention)
                ? staleConventionNotice(result.engine_convention, 'This comparison', conventionOf(runConvention))
                : null)
            }
          />
          <CompareResultView result={result} onWatch={onWatch} watching={open.isPending} />
        </>
      ) : (
        <p className="text-xs text-text-muted">
          Nothing compared yet. Each config runs the engine over this session&apos;s window, from its first bar to where
          the replay is now.
        </p>
      )}
    </div>
  )
}

function VariantEditorRow({
  row,
  index,
  configs,
  canRemove,
  issue,
  onChange,
  onRemove,
}: {
  row: VariantRow
  index: number
  configs: Array<{ id: string; label: string }>
  canRemove: boolean
  issue: string | null
  onChange: (patch: Partial<VariantRow>) => void
  onRemove: () => void
}) {
  const n = `Config ${String.fromCharCode(65 + index)}`
  const tri = (value: Tri, key: 'continuation' | 'meanReversion', label: string) => (
    <select
      aria-label={`${n} ${label}`}
      value={value}
      onChange={(e) => onChange({ [key]: e.target.value as Tri })}
      className={`propbt-input w-full ${value === 'base' ? 'text-text-muted' : ''}`}
    >
      {(['base', 'on', 'off'] as const).map((t) => (
        <option key={t} value={t}>
          {TRI_LABEL[t]}
        </option>
      ))}
    </select>
  )
  const rr = (value: string, key: 'continuationRr' | 'meanReversionRr', label: string) => (
    <select
      aria-label={`${n} ${label}`}
      value={value}
      onChange={(e) => onChange({ [key]: e.target.value } as Partial<VariantRow>)}
      className={`propbt-input w-full ${value === '' ? 'text-text-muted' : ''}`}
    >
      <option value="">As stored</option>
      <option value="1">1R</option>
      <option value="1.5">1.5R</option>
      <option value="2">2R</option>
    </select>
  )
  return (
    <>
      <input
        aria-label={`${n} name`}
        value={row.label}
        placeholder={`Config ${String.fromCharCode(65 + index)}`}
        onChange={(e) => onChange({ label: e.target.value })}
        className="propbt-input w-full"
      />
      <select
        aria-label={`${n} strategy`}
        value={row.configId}
        onChange={(e) => onChange({ configId: e.target.value })}
        title={configs.find((c) => c.id === row.configId)?.label}
        className="propbt-input w-full"
      >
        {configs.map((c) => (
          <option key={c.id} value={c.id}>
            {c.label}
          </option>
        ))}
      </select>
      {tri(row.continuation, 'continuation', 'continuation leg')}
      <input
        aria-label={`${n} continuation stop`}
        inputMode="decimal"
        value={row.continuationSl}
        placeholder="As stored"
        aria-invalid={issue?.startsWith('Continuation') || undefined}
        onChange={(e) => onChange({ continuationSl: e.target.value })}
        className="propbt-input w-full text-right tabular-nums"
      />
      {rr(row.continuationRr, 'continuationRr', 'continuation RR')}
      {tri(row.meanReversion, 'meanReversion', 'mean-reversion leg')}
      <input
        aria-label={`${n} mean-reversion stop`}
        inputMode="decimal"
        value={row.meanReversionSl}
        placeholder="As stored"
        aria-invalid={issue?.startsWith('Mean-reversion') || undefined}
        onChange={(e) => onChange({ meanReversionSl: e.target.value })}
        className="propbt-input w-full text-right tabular-nums"
      />
      {rr(row.meanReversionRr, 'meanReversionRr', 'mean-reversion RR')}
      <select
        aria-label={`${n} mean-reversion mode`}
        value={row.meanReversionMode}
        onChange={(e) => onChange({ meanReversionMode: e.target.value as VariantRow['meanReversionMode'] })}
        className={`propbt-input w-full ${row.meanReversionMode === '' ? 'text-text-muted' : ''}`}
      >
        <option value="">As stored</option>
        <option value="fade_break">Fade the break</option>
        <option value="join_break">Join the break</option>
      </select>
      {canRemove ? (
        <button
          type="button"
          aria-label={`Remove ${n}`}
          onClick={onRemove}
          className="flex h-7 w-7 items-center justify-center rounded text-text-muted hover:bg-surface-2 hover:text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg"
        >
          <X size={14} aria-hidden />
        </button>
      ) : (
        <span />
      )}
    </>
  )
}

function profitFactor(r: CompareRun): string {
  const pf = r.stats.profit_factor
  if (pf !== null) return pf.toFixed(2)
  return r.stats.wins > 0 ? '∞' : '-'
}

const tone = (v: number | null | undefined) => (v === null || v === undefined || v === 0 ? '' : v > 0 ? 'text-positive-fg' : 'text-negative-fg')

function CompareResultView({
  result,
  onWatch,
  watching,
}: {
  result: CompareResult
  onWatch: (r: CompareRun) => void
  watching: boolean
}) {
  const colors = useRunColors()
  const data = useMemo(() => mergeEquity(result.runs, result.window.start_balance), [result])
  const w = result.window
  return (
    <div className="flex flex-col gap-4">
      <p className="text-xs text-text-muted tabular-nums" aria-live="polite">
        {w.symbol} · {fmtEtLongDateTime(w.start)} to {fmtEtLongDateTime(w.end)} · {w.bars.toLocaleString()} bars · the
        engine, offline, with this session&apos;s account rules
      </p>

      <div>
        <div className="micro-label mb-2">Equity · P&amp;L from the starting balance</div>
        <ResponsiveContainer width="100%" height={240}>
          <LineChart data={data} margin={{ left: 8, right: 8 }} aria-label="Compared equity curves">
            <CartesianGrid strokeDasharray="3 3" stroke="var(--color-grid)" />
            <XAxis
              dataKey="time"
              type="number"
              scale="time"
              domain={['dataMin', 'dataMax']}
              tick={AXIS_TICK_STYLE}
              axisLine={AXIS_LINE_STYLE}
              tickLine={AXIS_LINE_STYLE}
              tickFormatter={(t) => fmtEtShort(Number(t))}
              minTickGap={64}
            />
            <YAxis
              tick={AXIS_TICK_STYLE}
              axisLine={AXIS_LINE_STYLE}
              tickLine={AXIS_LINE_STYLE}
              tickFormatter={(v) => fmtUsdWhole(Number(v))}
            />
            <Tooltip
              contentStyle={TOOLTIP_CONTENT_STYLE}
              labelFormatter={(t) => fmtEtLongDateTime(Number(t))}
              formatter={(v, name) => [fmtUsd(Number(v)), String(name)]}
            />
            <ReferenceLine y={0} stroke="var(--color-border)" />
            {[...result.runs].reverse().map((r) => (
              <Line
                key={r.key}
                dataKey={r.key}
                name={r.label}
                type="stepAfter"
                stroke={colors[result.runs.indexOf(r) % colors.length]}
                strokeWidth={1.5}
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>

      <table
        className="w-full border-collapse text-xs"
        style={{ maxWidth: 176 + result.runs.length * 168 }}
        data-testid="compare-table"
      >
        <thead>
          <tr className="text-right">
            <th className="micro-label h-7 pr-3 text-left font-medium" />
            {result.runs.map((r, i) => (
              <th key={r.key} className="h-8 px-3 text-right align-bottom font-medium text-text">
                <span className="inline-flex items-center gap-2">
                  <span
                    aria-hidden
                    className="inline-block h-2 w-2 rounded-full"
                    style={{ background: colors[i % colors.length] }}
                  />
                  {r.label}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="tabular-nums">
          <tr className="text-right text-text-muted">
            <th className="micro-label py-1 pr-3 text-left align-top font-medium">Changed</th>
            {result.runs.map((r) => (
              <td key={r.key} className="px-3 py-1 align-top">
                {overridesSummary(r.overrides)}
              </td>
            ))}
          </tr>
          <Metric label="Trades" cells={result.runs.map((r) => String(r.stats.trades))} />
          <Metric label="Win rate" cells={result.runs.map((r) => fmtPct(r.stats.win_rate))} />
          <Metric
            label="Expectancy"
            cells={result.runs.map((r) => (r.stats.expectancy_usd === null ? '-' : fmtUsd(r.stats.expectancy_usd)))}
            tones={result.runs.map((r) => tone(r.stats.expectancy_usd))}
          />
          <Metric label="Profit factor" cells={result.runs.map(profitFactor)} />
          <Metric label="Max drawdown" cells={result.runs.map((r) => fmtUsd(r.stats.max_drawdown_usd))} />
          <Metric
            label="Net P&L"
            cells={result.runs.map((r) => fmtUsd(r.stats.net_pnl_usd))}
            tones={result.runs.map((r) => tone(r.stats.net_pnl_usd))}
          />
          <tr className="text-right">
            <th className="micro-label h-7 pr-3 text-left font-medium">Verdict</th>
            {result.runs.map((r) => (
              <td key={r.key} className="px-3 py-1 align-top text-text">
                {VERDICT_LABEL[r.verdict]}
                {r.verdict_detail && <div className="text-text-muted">{r.verdict_detail}</div>}
              </td>
            ))}
          </tr>
          <tr className="text-right">
            <th className="h-7 pr-3" />
            {result.runs.map((r) => (
              <td key={r.key} className="h-7 px-3">
                <button
                  type="button"
                  disabled={watching}
                  onClick={() => onWatch(r)}
                  aria-label={`${r.opened_session_id ? 'Open' : 'Watch'} ${r.label} as a replay`}
                  className={`${BTN} -mr-3 text-text-muted hover:bg-surface-2 hover:text-text`}
                >
                  {r.opened_session_id ? 'Open replay' : 'Watch as replay'}
                </button>
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  )
}

export function Metric({ label, cells, tones }: { label: string; cells: string[]; tones?: string[] }) {
  return (
    <tr className="text-right">
      <th className="micro-label h-7 pr-3 text-left font-medium">{label}</th>
      {cells.map((c, i) => (
        <td key={i} className={`h-7 px-3 ${tones?.[i] || 'text-text'}`}>
          {c}
        </td>
      ))}
    </tr>
  )
}
