import { useMemo, useState, type ReactNode } from 'react'
import {
  usePassLabConfig, usePassLabGrid, usePassLabStatus, usePassLabTop10, useRequestPassLabSample,
} from '../api/hooks'
import type { PassLabConfigDetail, PassLabGridRow, PassLabGrossInterval, PassLabGrossRow, PassLabInstrumentSummary, PassLabStatus, PassLabTop10Row } from '../api/types'
import EmptyState from '../components/EmptyState'
import Skeleton from '../components/Skeleton'
import {
  AccountsCurve, BenchmarkStrip, DaysToPass, FailSplit, GapCiChart, GapHeatmap, HeatLegend,
} from '../passlab/charts'
import {
  SYNTHETIC_BANNER, SYNTHETIC_DETAIL, armLabel, dedupLabel, describeConfig, evidenceLabel, fmtAccounts, fmtCi, fmtCiR, fmtDays, fmtGap,
  fmtGapRange, fmtPeriods, fmtR, fmtRank, fmtRate, fmtRisk, fmtT, fmtTarget, fmtUsdWhole, gapScale, gapTextClass, heatGrid, parseCost,
  sampleButtons, sentence, settingsOf, signalSetLabel, stressNote, withSettings, type Settings,
} from '../passlab/views'

const FOCUS = 'focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg'
const MICRO = 'text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted'

function SyntheticBanner() {
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 bg-warning/15 px-4 py-2" data-testid="synthetic-banner">
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true" className="shrink-0 text-warning">
        <path d="M8 2.5 14.5 13.5H1.5L8 2.5Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        <path d="M8 6.5V9.5M8 11.5V11.51" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
      <strong className="text-[13px] font-medium text-text">{SYNTHETIC_BANNER}</strong>
      <span className="text-xs text-text-muted">{SYNTHETIC_DETAIL}</span>
    </div>
  )
}

function Toggle<T extends string | number | boolean | null>({ label, value, options, onChange }: {
  label: string
  value: T
  options: { value: T; label: string }[]
  onChange: (value: T) => void
}) {
  return (
    <div className="flex items-center gap-2" role="group" aria-label={label}>
      <span className="text-xs text-text-muted">{label}</span>
      <div className="flex gap-1">
        {options.map((o) => (
          <button
            key={String(o.value)}
            onClick={() => onChange(o.value)}
            aria-pressed={value === o.value}
            className={`h-7 rounded px-2 text-xs transition-colors duration-150 ${FOCUS} ${
              value === o.value ? 'bg-surface-2 text-text' : 'text-text-muted hover:bg-surface-2/50 hover:text-text active:bg-surface-2'
            }`}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  )
}

function Section({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="min-w-0">
      <h3 className="text-[13px] font-medium text-text">{title}</h3>
      {note && <p className="mt-1 text-xs text-text-muted">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  )
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div>
      <div className={MICRO}>{label}</div>
      <div className="mt-1 text-xl font-medium tabular-nums leading-[1.1] text-text">{value}</div>
      {note && <div className="mt-1 text-xs tabular-nums text-text-muted">{note}</div>}
    </div>
  )
}

function Hero({ symbol, detail, status }: { symbol: string; detail: PassLabConfigDetail; status: PassLabStatus }) {
  const primary = detail.gap_ci.L60
  return (
    <div className="grid gap-x-8 gap-y-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div>
        <div className={MICRO}>Pass-rate gap · {symbol}</div>
        {/* The largest number on the panel, by design: the top raw pass rate is never the result. */}
        <div className={`mt-1 text-[28px] font-semibold tabular-nums leading-[1.1] ${gapTextClass(detail.gap)}`} data-testid="hero-gap">{fmtGap(detail.gap)}</div>
        <div className="mt-2 text-xs text-text-muted">Strategy minus the mean of {status.meta?.null_seeds as number} null seeds, same config, same start dates</div>
        <div className="mt-1 text-xs tabular-nums text-text">95% CI, L = 60: {primary ? fmtCi(primary) : 'n/a'}</div>
        <div className="mt-1 text-xs text-text">{evidenceLabel(detail, symbol, status.instruments)}</div>
        <div className="mt-2 text-xs text-text-muted">
          {describeConfig(detail)}
          {detail.duplicates > 1 && <span className="tabular-nums"> · {dedupLabel(detail.duplicates)}</span>}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-4">
        <Kpi label="Strategy pass rate" value={fmtRate(detail.pass_rate)} note={`CI ${fmtRate(detail.pass_rate_ci[0])} to ${fmtRate(detail.pass_rate_ci[1])}`} />
        <Kpi label="Null pass rate" value={fmtRate(detail.null_pass_rate)} note={`Seeds ${fmtRate(detail.null_seed_range[0])} to ${fmtRate(detail.null_seed_range[1])}`} />
        <Kpi label="Accounts per pass" value={fmtAccounts(detail.accounts_per_pass)} note={`Null ${fmtAccounts(detail.null_accounts_per_pass)}`} />
        <Kpi label="Median days to pass" value={fmtDays(detail.to_pass.median_days)} note={`p90 ${fmtDays(detail.to_pass.p90_days)}`} />
        <div className="col-span-2 md:col-span-4">
          <div className={MICRO}>Gap, 95% CI by block length</div>
          <div className="mt-2"><GapCiChart gap={detail.gap} ci={detail.gap_ci} /></div>
        </div>
      </div>
    </div>
  )
}

function Top10Table({ rows, caveat, selectedId, onSelect }: {
  rows: PassLabTop10Row[]
  caveat: string
  selectedId: string | null
  onSelect: (id: string) => void
}) {
  const head = (label: string, align = 'text-right') => <th scope="col" className={`whitespace-nowrap px-2 py-1 ${MICRO} ${align}`}>{label}</th>
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <caption className="pb-2 text-left text-xs text-text" data-testid="top10-caveat">{sentence(caveat)}</caption>
        <thead>
          <tr>
            {head('#', 'text-left')}
            {head('Config', 'text-left')}
            {head('Gap')}
            {head('95% CI, L = 60')}
            {head('Strategy')}
            {head('Null')}
            {head('Accts/pass')}
            {head('Same as')}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr
              key={row.id}
              tabIndex={0}
              aria-selected={row.id === selectedId}
              onClick={() => onSelect(row.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  onSelect(row.id)
                }
              }}
              className={`h-8 cursor-pointer transition-colors duration-150 ${FOCUS} ${row.id === selectedId ? 'bg-surface-2' : 'hover:bg-surface-2/50 active:bg-surface-2'}`}
            >
              <td className="px-2 text-left tabular-nums text-text-muted">{i + 1}</td>
              <td className="whitespace-nowrap px-2 text-text">
                {describeConfig(row)}
                {row.evidence && <span className="ml-2 inline-block h-2 w-2 rounded-full bg-text" title="Meets the evidence rule" aria-label="Meets the evidence rule" />}
              </td>
              <td className={`num whitespace-nowrap px-2 font-medium ${gapTextClass(row.gap)}`}>{fmtGap(row.gap)}</td>
              <td className="num whitespace-nowrap px-2 text-text-muted">{row.gap_ci.L60 ? fmtCi(row.gap_ci.L60) : 'n/a'}</td>
              <td className="num px-2 text-text">{fmtRate(row.pass_rate)}</td>
              <td className="num px-2 text-text">{fmtRate(row.null_pass_rate)}</td>
              <td className="num px-2 text-text">{fmtAccounts(row.accounts_per_pass)}</td>
              <td className="num whitespace-nowrap px-2 text-text-muted">{dedupLabel(row.duplicates)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function SettingsRow({ selected, rows, onSelect }: { selected: PassLabGridRow; rows: PassLabGridRow[]; onSelect: (id: string) => void }) {
  const settings = settingsOf(selected)
  const change = (patch: Partial<Settings>) => {
    const next = withSettings(rows, selected, patch)
    if (next) onSelect(next.id)
  }
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2" data-testid="settings-row">
      <Toggle label="Max trades" value={settings.max_trades} options={[{ value: 1, label: '1' }, { value: 2, label: '2' }]} onChange={(v) => change({ max_trades: v })} />
      <Toggle label="Profit stop" value={settings.profit_stop} options={[{ value: null, label: 'None' }, { value: 1500, label: '$1,500' }]} onChange={(v) => change({ profit_stop: v })} />
      <Toggle label="Daily loss limit" value={settings.dll_on} options={[{ value: true, label: 'On' }, { value: false, label: 'Off' }]} onChange={(v) => change({ dll_on: v })} />
      <Toggle label="Consistency" value={settings.consistency} options={[{ value: 0.5, label: '50%' }, { value: 0.55, label: '55%' }]} onChange={(v) => change({ consistency: v })} />
      <Toggle label="Session" value={settings.session_arm} options={[{ value: 'first_signal', label: armLabel('first_signal') }, { value: 'ny_only', label: armLabel('ny_only') }]} onChange={(v) => change({ session_arm: v })} />
    </div>
  )
}

function Line({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1 text-xs">
      <span className="text-text-muted">{label}</span>
      <span className="tabular-nums text-text">{value}</span>
    </div>
  )
}

function DescriptiveBlock({ detail, instrument, neighbours }: {
  detail: PassLabConfigDetail
  instrument: PassLabInstrumentSummary
  neighbours: PassLabTop10Row['neighbours'] | null
}) {
  const line = (label: string, value: string) => <Line key={label} label={label} value={value} />
  const share = detail.session_share
  return (
    <div className="grid gap-x-8 gap-y-6 md:grid-cols-3">
      <div>
        <div className={MICRO}>Gap by start year</div>
        <div className="mt-2">{Object.entries(detail.gap_by_year).map(([year, gap]) => line(year, fmtGap(gap)))}</div>
      </div>
      <div>
        <div className={MICRO}>This config</div>
        <div className="mt-2">
          {line('Strategy long fraction', fmtRate(detail.long_fraction))}
          {share && line('Asia share of trades', fmtRate(share.asia))}
          {share && line('London share', fmtRate(share.london))}
          {share && line('NY share', fmtRate(share.ny))}
          {line('Cap-bound entries', fmtRate(detail.cap_bind_rate))}
          {line('1-lot floor overshoots', fmtRate(detail.floor_overshoot_rate))}
        </div>
      </div>
      <div>
        <div className={MICRO}>{neighbours ? 'Neighbours, gap' : 'Known engine issues, attempts touched'}</div>
        <div className="mt-2">
          {neighbours
            ? neighbours.map((n) => line(`${fmtRisk(n.risk_usd)} · ${fmtTarget(n.target_r)}`, fmtGap(n.gap)))
            : (
              <>
                {line('Gap-day stale balance', (instrument.touches.stale_eod ?? 0).toLocaleString('en-US'))}
                {line('Crossed a phantom night', (instrument.touches.phantom_crossed ?? 0).toLocaleString('en-US'))}
                {line('Traded a phantom night', (instrument.touches.phantom_trade ?? 0).toLocaleString('en-US'))}
                {line('Of all attempts', (instrument.touches.attempts ?? 0).toLocaleString('en-US'))}
              </>
            )}
        </div>
      </div>
    </div>
  )
}

function TableHead({ label, align = 'text-right' }: { label: string; align?: string }) {
  return <th scope="col" className={`whitespace-nowrap px-2 py-1 ${MICRO} ${align}`}>{label}</th>
}

// One row of the Top 10 per config: the base gap beside what Amendment 2 reports about it.
function ReportOnlyTop10({ rows, note }: { rows: PassLabTop10Row[]; note: string }) {
  const caption = `Top 10 as ranked at base costs, not re-ranked.${note ? ` Stressed at ${note}.` : ''}`
  return (
    <div>
      <p className="pb-2 text-xs text-text-muted">{caption}</p>
      <div className="overflow-x-auto">
      <table className="w-full max-w-5xl text-xs" aria-label={caption}>
        <thead>
          <tr>
            <TableHead label="#" align="text-left" />
            <TableHead label="Config" align="text-left" />
            <TableHead label="Gap" />
            <TableHead label="Stressed gap" />
            <TableHead label="Stressed 95% CI, L = 60" />
            <TableHead label="Rotations, gap" />
            <TableHead label="Anti-A" />
            <TableHead label="t" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={row.id} className="h-8 transition-colors duration-150 hover:bg-surface-2/50">
              <td className="px-2 text-left tabular-nums text-text-muted">{i + 1}</td>
              <td className="whitespace-nowrap px-2 text-text">{describeConfig(row)}</td>
              <td className={`num whitespace-nowrap px-2 ${gapTextClass(row.gap)}`}>{fmtGap(row.gap)}</td>
              <td className={`num whitespace-nowrap px-2 ${gapTextClass(row.stress.gap)}`}>{fmtGap(row.stress.gap)}</td>
              <td className="num whitespace-nowrap px-2 text-text-muted">{fmtCi(row.stress.gap_ci)}</td>
              <td className="num whitespace-nowrap px-2 text-text-muted">{fmtGapRange(row.placebo_gap_range)}</td>
              <td className="num whitespace-nowrap px-2 text-text-muted">{fmtGap(row.anti_a_gap)}</td>
              <td className="num px-2 text-text">{fmtT(row.t)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  )
}

function GrossTable({ rows, pick, caption, extraBlocks }: {
  rows: PassLabGrossRow[]
  pick: (row: PassLabGrossRow) => PassLabGrossInterval
  caption: string
  extraBlocks?: boolean
}) {
  return (
    <div>
      <p className="pb-2 text-xs text-text-muted">{caption}</p>
      <div className="overflow-x-auto">
      <table className="w-full max-w-5xl text-xs" aria-label={caption}>
        <thead>
          <tr>
            <TableHead label="Signals" align="text-left" />
            <TableHead label="Target" align="text-left" />
            <TableHead label="Count" />
            <TableHead label="Strategy, R" />
            <TableHead label="Null, R" />
            <TableHead label="Difference, R" />
            <TableHead label="95% CI, L = 20" />
            {extraBlocks && <TableHead label="L = 5" />}
            {extraBlocks && <TableHead label="L = 60" />}
            <TableHead label="Seeds, R" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const part = pick(row)
            return (
              <tr key={`${row.signal_set}-${row.target_r}`} className="h-8 transition-colors duration-150 hover:bg-surface-2/50">
                <td className="whitespace-nowrap px-2 text-text-muted">{signalSetLabel(row.signal_set)}</td>
                <td className="px-2 tabular-nums text-text">{fmtTarget(row.target_r)}</td>
                <td className="num px-2 text-text-muted">{part.n_a.toLocaleString('en-US')}</td>
                <td className="num px-2 text-text">{fmtR(part.a_mean_r)}</td>
                <td className="num px-2 text-text">{fmtR(part.null_mean_r)}</td>
                <td className="num px-2 font-medium text-text">{fmtR(part.diff)}</td>
                <td className="num whitespace-nowrap px-2 text-text-muted">{fmtCiR(part.ci.L20)}</td>
                {extraBlocks && <td className="num whitespace-nowrap px-2 text-text-muted">{fmtCiR(part.ci.L5)}</td>}
                {extraBlocks && <td className="num whitespace-nowrap px-2 text-text-muted">{fmtCiR(part.ci.L60)}</td>}
                <td className="num whitespace-nowrap px-2 text-text-muted">{fmtCiR(part.seed_mean_range)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      </div>
    </div>
  )
}

// Docs/experiments/E2_prereg.md Amendment 2, items 1 to 4. Nothing here can promote or demote a config.
function ReportOnlyBlock({ instrument, top10, status }: { instrument: PassLabInstrumentSummary; top10: PassLabTop10Row[]; status: PassLabStatus }) {
  const { placebo, max_t: maxT, gross_r: gross } = instrument
  const seeds = maxT.seed_largest.filter((v): v is number => v !== null)
  return (
    <Section title="Report-only checks" note="None of these can promote or demote a config. The evidence rule's verdict stands whatever they say.">
      <div className="flex flex-col gap-6" data-testid="report-only">
        <div className="grid gap-x-8 gap-y-6 lg:grid-cols-2">
          <div className="min-w-0">
            <div className={MICRO}>Direction-structure placebo</div>
            <p className="mt-2 text-[13px] font-medium text-text" data-testid="placebo-label">{sentence(placebo.label)}</p>
            <p className="mt-1 text-xs text-text-muted">
              A's directions rotated within each leg and session, so its long bias and persistence stay and the link to that day's market goes. One dot per rotation: its largest gap on any config. The line is the strategy's largest gap. Not a p-value.
            </p>
            <div className="mt-3">
              <BenchmarkStrip
                benchmark={placebo.rotation_values}
                gap={placebo.a_largest_gap}
                largestGap={placebo.a_largest_gap}
                itemName="Rotation"
                ariaLabel={`Each of ${placebo.rotation_values.length} rotations' largest gap across all configs, largest ${fmtGap(placebo.largest_rotation)}. Strategy's largest gap ${fmtGap(placebo.a_largest_gap)}.`}
                tableLabel="Each rotation's largest gap across all configs"
              />
            </div>
            <Line label="Strategy's largest gap, the line" value={fmtGap(placebo.a_largest_gap)} />
            <Line label="Largest of the rotations" value={fmtGap(placebo.largest_rotation)} />
            <Line label="Anti-A's largest gap, a sign check outside the label" value={fmtGap(placebo.anti_a_largest)} />
          </div>
          <div className="min-w-0">
            <div className={MICRO}>Studentized max-T, descriptive</div>
            <p className="mt-2 text-xs text-text-muted">Gap divided by the spread of the null seeds in that config. Outside the evidence rule: 20 seeds give a noisy spread, and a very small one gives a very large t.</p>
            <div className="mt-2">
              <Line label="Strategy's largest t" value={fmtT(maxT.a_largest)} />
              <Line label="Largest of the seeds' largest t" value={seeds.length ? fmtT(Math.max(...seeds)) : 'undefined'} />
              <Line label="Strategy's rank" value={fmtRank(maxT.a_rank, maxT.seed_largest.length + 1)} />
              <Line label="Configs with no seed spread, excluded" value={maxT.zero_spread_configs.toLocaleString('en-US')} />
              <Line label="Of those, strategy above the seeds" value={maxT.zero_spread_a_above.toLocaleString('en-US')} />
              <Line label="Seed values undefined in other configs" value={maxT.seed_undefined_cells.toLocaleString('en-US')} />
            </div>
          </div>
        </div>
        <ReportOnlyTop10 rows={top10} note={stressNote(status.meta?.stress)} />
        <div>
          <div className={MICRO}>Gross R, strategy against null</div>
          <p className="mt-2 text-xs text-text-muted">
            One contract, no account rules and no costs. 16 intervals across both instruments, heavily correlated and not corrected, with no decision attached. Not blind: R1 and R2 reported about −0.09 R per trade net.
          </p>
          <div className="mt-3">
            <GrossTable rows={gross} pick={(r) => r.per_signal} caption="Per signal, primary: each signal traded on its own, so strategy and null differ only in direction." />
          </div>
          <details className="mt-3">
            <summary className={`w-fit cursor-pointer rounded py-1 text-xs text-text-muted hover:text-text active:text-text ${FOCUS}`}>Show per taken trade and other block lengths</summary>
            <div className="mt-2 flex flex-col gap-4">
              <GrossTable rows={gross} pick={(r) => r.per_signal} extraBlocks caption="Per signal, with L = 5 and L = 60." />
              <GrossTable rows={gross} pick={(r) => r.per_trade} extraBlocks caption="Per taken trade: the open-position rule applies, so strategy and null take different trades. The count is the strategy's." />
            </div>
          </details>
        </div>
      </div>
    </Section>
  )
}

function ReplayAndCost({ symbol, detail, status, costText, onCostText }: {
  symbol: string
  detail: PassLabConfigDetail
  status: PassLabStatus
  costText: string
  onCostText: (text: string) => void
}) {
  const request = useRequestPassLabSample()
  const buttons = sampleButtons(status, detail)
  return (
    <div className="grid gap-x-8 gap-y-6 md:grid-cols-2">
      <Section title="Open a sample attempt in replay" note={status.sample_rerun.reason ?? 'The median-duration attempt, re-run on the real engine.'}>
        <div className="flex flex-wrap items-center gap-2">
          {buttons.map((b) => (
            <button
              key={b.outcome}
              disabled={b.disabled || request.isPending}
              onClick={() => request.mutate({ symbol, configId: detail.id, outcome: b.outcome })}
              className={`h-7 rounded bg-surface-2 px-3 text-xs text-text transition-colors duration-150 hover:bg-surface-2-hover disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-surface-2 ${FOCUS}`}
              data-testid={`sample-${b.outcome}`}
            >
              {b.label}
              {b.date && <span className="ml-2 tabular-nums text-text-muted">{b.date}</span>}
            </button>
          ))}
        </div>
        {request.isError && <p className="mt-2 text-xs text-text-muted">{(request.error as Error).message}</p>}
      </Section>
      <Section title="Cost per pass" note="Enter your own price per billing period; none is assumed. Each attempt is billed every 30 days from its start. An approximation that can sit above or below real billing, without the activation fee. Passing the Combine is not money earned.">
        <div className="max-w-sm">
          <label className="flex items-center justify-between gap-2 pb-1 text-xs text-text-muted">
            Price per billing period, $
            <input
              value={costText}
              onChange={(e) => onCostText(e.target.value)}
              inputMode="decimal"
              placeholder="none"
              aria-invalid={costText.trim() !== '' && parseCost(costText) === undefined}
              className={`h-7 w-20 rounded bg-surface-2 px-2 text-right text-xs tabular-nums text-text transition-colors duration-150 placeholder:text-text-muted hover:bg-surface-2-hover ${FOCUS}`}
            />
          </label>
          <div data-testid="periods-per-pass">
            <Line label="Billing periods per pass, strategy" value={fmtPeriods(detail.billing_periods_per_pass)} />
            <Line label="Billing periods per pass, null" value={fmtPeriods(detail.null_billing_periods_per_pass)} />
          </div>
          {detail.period_price !== null && detail.period_price !== undefined && (
            <div data-testid="cost-per-pass">
              <Line label="Cost per pass, strategy" value={fmtUsdWhole(detail.cost_per_pass)} />
              <Line label="Cost per pass, null" value={fmtUsdWhole(detail.null_cost_per_pass)} />
            </div>
          )}
        </div>
      </Section>
    </div>
  )
}

function LoadingShape() {
  return (
    <div className="flex flex-col gap-6 p-4">
      <Skeleton className="h-7 w-96" />
      <Skeleton className="h-24" />
      <div className="grid gap-6 lg:grid-cols-2"><Skeleton className="h-64" /><Skeleton className="h-64" /></div>
    </div>
  )
}

function InstrumentView({ symbol, status, instrument }: { symbol: string; status: PassLabStatus; instrument: PassLabInstrumentSummary }) {
  const { data: rows } = usePassLabGrid(symbol)
  const { data: top10 } = usePassLabTop10(symbol)
  const [selectedId, setSelectedId] = useState(instrument.largest_gap_id)
  const [costText, setCostText] = useState('')
  const cost = parseCost(costText)
  const { data: detail } = usePassLabConfig(symbol, selectedId, cost)
  const selected = useMemo(() => rows?.find((r) => r.id === selectedId) ?? null, [rows, selectedId])
  const scale = useMemo(() => gapScale(rows ?? []), [rows])
  const grid = useMemo(() => (rows && selected ? heatGrid(rows, settingsOf(selected)) : null), [rows, selected])
  const neighbours = top10?.rows.find((r) => r.id === selectedId)?.neighbours ?? null

  if (!rows || !top10 || !detail || !selected || !grid) return <LoadingShape />

  return (
    <div className={`flex flex-col gap-6 px-4 pb-6 pt-4 transition-opacity duration-150 ${detail.id !== selectedId ? 'opacity-60' : ''}`}>
      <SettingsRow selected={selected} rows={rows} onSelect={setSelectedId} />
      <Hero symbol={symbol} detail={detail} status={status} />

      <div className="grid gap-x-8 gap-y-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Section title="Top 10 by gap">
          <Top10Table rows={top10.rows} caveat={top10.caveat} selectedId={selectedId} onSelect={setSelectedId} />
        </Section>
        <div className="flex min-w-0 flex-col gap-6">
          <Section title="Gap by risk and target" note="At the settings above. Select a cell to open that config.">
            <GapHeatmap grid={grid} scale={scale} selectedId={selectedId} onSelect={(row) => setSelectedId(row.id)} />
            <div className="mt-2"><HeatLegend scale={scale} /></div>
          </Section>
          <Section
            title="Selection benchmark"
            note={`How large a best-of-${instrument.n_distinct} gap gets from coin flips: one dot per null seed. The line is this config.`}
          >
            <BenchmarkStrip benchmark={instrument.benchmark} gap={detail.gap} largestGap={instrument.largest_gap} />
          </Section>
        </div>
      </div>

      <div className="grid gap-x-8 gap-y-6 lg:grid-cols-2 xl:grid-cols-3">
        <Section title="At least one pass within k accounts" note="Chained accounts, Kaplan-Meier. The independent line overstates when losses cluster.">
          <AccountsCurve detail={detail} />
        </Section>
        <Section title="Days to pass" note="Among attempts that passed, out of all starts.">
          <DaysToPass detail={detail} />
        </Section>
        <Section title="How attempts ended" note="Shares of all starts. Timeouts count as not passed.">
          <FailSplit detail={detail} />
        </Section>
      </div>

      <Section title="Descriptive only" note="None of this can promote a config.">
        <DescriptiveBlock detail={detail} instrument={instrument} neighbours={neighbours} />
      </Section>

      <ReportOnlyBlock instrument={instrument} top10={top10.rows} status={status} />

      <ReplayAndCost symbol={symbol} detail={detail} status={status} costText={costText} onCostText={setCostText} />

      <p className="text-[11px] tabular-nums text-text-muted">
        {status.synthetic ? 'Synthetic fixture' : `Commit ${String(status.meta?.git_commit ?? '').slice(0, 7)}`} · generated {String(status.meta?.created_utc ?? '')} ·
        engine convention v{String(status.meta?.engine_convention ?? '')} · rules v{String(status.meta?.rules_version ?? '')} · in-sample only · {instrument.n_nominal} nominal, {instrument.n_distinct} distinct configs · {instrument.n_starts} starts
      </p>
    </div>
  )
}

// The E2 Pass Lab dashboard (docs/experiments/E2_prereg.md sections 7 and 9). Renders server values only. Used both as
// a dock panel and as the landing tab, because the run Workspace only mounts once a run is selected.
export default function PassLabPanel() {
  const { data: status, isLoading, isError, error } = usePassLabStatus()
  const [symbol, setSymbol] = useState<string | null>(null)
  const active = status?.instruments.find((i) => i.symbol === symbol) ?? status?.instruments[0] ?? null

  if (isLoading) return <LoadingShape />
  if (isError) return <EmptyState title="Could not load Pass Lab results." hint={(error as Error).message} />
  if (!status?.available || !active) {
    return <EmptyState title="No Pass Lab results yet." hint="The grid has not run, and no synthetic fixture has been generated." />
  }

  return (
    <div className="h-full w-full overflow-auto bg-bg">
      {/* Stays in view while the page scrolls, so neither message can be scrolled away from the numbers. */}
      <div className="sticky top-0 z-20 bg-bg">
        {status.synthetic && <SyntheticBanner />}
        <div className="px-4 py-2 text-xs text-text-muted" data-testid="sticky-caveat">{sentence(status.caveat ?? '')}</div>
      </div>
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 pt-2">
        <h2 className="text-base font-medium text-text">Pass Lab</h2>
        <div className="flex gap-1" role="tablist" aria-label="Instrument">
          {status.instruments.map((i) => (
            <button
              key={i.symbol}
              role="tab"
              aria-selected={i.symbol === active.symbol}
              onClick={() => setSymbol(i.symbol)}
              className={`h-7 rounded px-3 text-xs transition-colors duration-150 ${FOCUS} ${
                i.symbol === active.symbol ? 'bg-surface-2 text-text' : 'text-text-muted hover:bg-surface-2/50 hover:text-text active:bg-surface-2'
              }`}
            >
              {i.symbol}
            </button>
          ))}
        </div>
        <p className="min-w-0 text-[13px] text-text">{status.headline}</p>
      </header>
      {status.stale_reasons.length > 0 && (
        <p className="px-4 pt-2 text-xs text-text">These results are stale: {status.stale_reasons.join('; ')}.</p>
      )}
      {/* Keyed, so each instrument opens on its own largest gap and nothing carries over between them. */}
      <InstrumentView key={active.symbol} symbol={active.symbol} status={status} instrument={active} />
    </div>
  )
}
