// Hand-written SVG for the Pass Lab panel. Each chart draws at its container's real pixel width, so 11px text stays
// 11px. Strategy is the accent and the null is a quiet neutral (emphasis, not two competing hues), and text always
// wears text tokens. Every chart has its values in a table too, so nothing depends on hovering.
import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject } from 'react'
import type { PassLabConfigDetail, PassLabGridRow } from '../api/types'
import {
  NULL_COLOR, accountsRows, type AccountsDetail, barPath, daysRows, dedupLabel, describeConfig, evenTicks, failParts, fmtCi, fmtGap, fmtGapShort, fmtRate,
  fmtRisk, fmtTarget, gapTextClass, heatFill, linePath, linear, niceMax, niceTicks, swarm, type DaysRow, type HeatGrid,
} from './views'

const STRATEGY_COLOR = 'var(--color-accent)'
const AXIS_TEXT = { fontSize: 11, fill: 'var(--color-text-muted)' } as const
const TABULAR = { fontVariantNumeric: 'tabular-nums' } as const
const FOCUS = 'focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg'

export function useWidth(fallback = 320): [RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(fallback)
  useLayoutEffect(() => {
    const node = ref.current
    if (!node) return
    setWidth(node.clientWidth || fallback)
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width) || fallback))
    observer.observe(node)
    return () => observer.disconnect()
  }, [fallback])
  return [ref, width]
}

export function Tooltip({ x, y, width, children }: { x: number; y: number; width: number; children: ReactNode }) {
  const left = Math.min(Math.max(x + 12, 0), Math.max(width - 208, 0))
  return (
    <div
      role="status"
      aria-live="off"
      className="pointer-events-none absolute z-10 w-[200px] rounded bg-surface-2 px-2 py-1 text-xs text-text shadow-[var(--shadow-panel-float)]"
      style={{ left, top: y }}
    >
      {children}
    </div>
  )
}

export function TooltipRow({ color, dashed, label, value }: { color?: string; dashed?: boolean; label: string; value: string }) {
  return (
    <div className="flex items-center gap-2 py-px">
      <span className="tabular-nums font-medium text-text">{value}</span>
      <span className="ml-auto flex items-center gap-1 text-text-muted">
        {label}
        {color && <LineKey color={color} dashed={dashed} />}
      </span>
    </div>
  )
}

function LineKey({ color, dashed }: { color: string; dashed?: boolean }) {
  return (
    <svg width="16" height="8" aria-hidden="true" className="shrink-0">
      <line x1="0" x2="16" y1="4" y2="4" stroke={color} strokeWidth="2" strokeLinecap="round" strokeDasharray={dashed ? '2 4' : undefined} />
    </svg>
  )
}

export function Legend({ items }: { items: { label: string; color: string; dashed?: boolean; bar?: boolean }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-text-muted">
      {items.map((item) => (
        <span key={item.label} className="flex items-center gap-1">
          {item.bar ? (
            <span className="inline-block h-2 w-2 rounded-sm" style={{ background: item.color }} />
          ) : (
            <LineKey color={item.color} dashed={item.dashed} />
          )}
          {item.label}
        </span>
      ))}
    </div>
  )
}

export function ValuesTable({ head, rows, label }: { head: string[]; rows: (string | number)[][]; label: string }) {
  return (
    <details className="mt-2">
      <summary className={`w-fit cursor-pointer rounded py-1 text-xs text-text-muted hover:text-text active:text-text ${FOCUS}`}>Show values</summary>
      <div className="mt-1 max-h-48 overflow-auto">
        <table className="w-full text-xs" aria-label={label}>
          <thead>
            <tr>
              {head.map((h, i) => (
                <th key={h} scope="col" className={`py-1 text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted ${i === 0 ? 'text-left' : 'text-right'}`}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={String(row[0])}>
                {row.map((cell, i) => (
                  <td key={i} className={`py-1 ${i === 0 ? 'text-left tabular-nums text-text-muted' : 'num text-text'}`}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

// ---- gap heatmap ------------------------------------------------------------------------------------------------

export function GapHeatmap({ grid, scale, selectedId, onSelect }: {
  grid: HeatGrid
  scale: number
  selectedId: string | null
  onSelect: (row: PassLabGridRow) => void
}) {
  const [ref, width] = useWidth(420)
  const [hover, setHover] = useState<{ row: PassLabGridRow; x: number; y: number } | null>(null)
  const margin = { left: 40, top: 24 }
  const cellHeight = 44
  const gap = 2
  const cellWidth = Math.max((width - margin.left) / Math.max(grid.risks.length, 1), 32)
  const height = margin.top + grid.targets.length * cellHeight

  const select = (e: KeyboardEvent, row: PassLabGridRow) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onSelect(row)
    }
  }

  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="group" aria-label="Pass-rate gap by risk per trade and target, at the selected settings">
        {grid.risks.map((risk, c) => (
          <text key={risk} x={margin.left + c * cellWidth + cellWidth / 2} y={14} textAnchor="middle" style={{ ...AXIS_TEXT, ...TABULAR }}>
            {fmtRisk(risk)}
          </text>
        ))}
        {grid.targets.map((target, r) => (
          <text key={target} x={margin.left - 8} y={margin.top + r * cellHeight + cellHeight / 2 + 4} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>
            {fmtTarget(target)}
          </text>
        ))}
        {grid.cells.map((cells, r) =>
          cells.map((row, c) => {
            if (!row) return null
            const x = margin.left + c * cellWidth
            const y = margin.top + r * cellHeight
            const selected = row.id === selectedId
            return (
              <g
                key={row.id}
                role="button"
                tabIndex={0}
                aria-pressed={selected}
                aria-label={`${fmtRisk(row.risk_usd)} risk, ${fmtTarget(row.target_r)} target: gap ${fmtGap(row.gap)}${row.evidence ? ', meets the evidence rule' : ''}`}
                className="group cursor-pointer outline-none"
                onClick={() => onSelect(row)}
                onKeyDown={(e) => select(e, row)}
                onPointerMove={(e) => {
                  const box = e.currentTarget.ownerSVGElement?.getBoundingClientRect()
                  setHover({ row, x: e.clientX - (box?.left ?? 0), y: e.clientY - (box?.top ?? 0) + 12 })
                }}
                onPointerLeave={() => setHover(null)}
                onFocus={() => setHover({ row, x, y: y + cellHeight })}
                onBlur={() => setHover(null)}
              >
                <rect
                  x={x + gap / 2}
                  y={y + gap / 2}
                  width={cellWidth - gap}
                  height={cellHeight - gap}
                  rx={4}
                  fill={heatFill(row.gap, scale)}
                  stroke={selected ? 'var(--color-text)' : 'transparent'}
                  strokeWidth={2}
                  className={`transition-[stroke] duration-150 ${selected ? '' : 'group-hover:stroke-[var(--color-border-hover)] group-active:stroke-[var(--color-text-muted)]'}`}
                />
                <rect
                  x={x + 4}
                  y={y + 4}
                  width={cellWidth - 8}
                  height={cellHeight - 8}
                  rx={2}
                  fill="none"
                  stroke="var(--color-text)"
                  strokeWidth={2}
                  className="opacity-0 group-focus-visible:opacity-100"
                />
                <text x={x + cellWidth / 2} y={y + (row.duplicates > 1 ? 20 : 26)} textAnchor="middle" style={{ fontSize: 12, fill: 'var(--color-text)', ...TABULAR }}>
                  {fmtGapShort(row.gap)}
                </text>
                {row.duplicates > 1 && (
                  <text x={x + cellWidth / 2} y={y + 34} textAnchor="middle" style={{ fontSize: 11, fill: 'var(--color-text)', ...TABULAR }}>≡ {row.duplicates}</text>
                )}
                {row.evidence && <circle cx={x + cellWidth - 10} cy={y + 10} r={4} fill="var(--color-text)" stroke="var(--color-bg)" strokeWidth={2} />}
              </g>
            )
          }),
        )}
      </svg>
      {hover && (
        <Tooltip x={hover.x} y={hover.y} width={width}>
          <div className={`font-medium tabular-nums ${gapTextClass(hover.row.gap)}`}>{fmtGap(hover.row.gap)}</div>
          <div className="text-text-muted">{describeConfig(hover.row)}</div>
          <TooltipRow label="Strategy" value={fmtRate(hover.row.pass_rate)} />
          <TooltipRow label="Null" value={fmtRate(hover.row.null_pass_rate)} />
          {hover.row.duplicates > 1 && <div className="text-text-muted">{dedupLabel(hover.row.duplicates)}</div>}
        </Tooltip>
      )}
    </div>
  )
}

export function HeatLegend({ scale }: { scale: number }) {
  const steps = [-1, -0.5, 0, 0.5, 1]
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-text-muted">
      <span className="flex items-center gap-1 tabular-nums">
        {fmtGapShort(-scale)}
        <span className="flex gap-0.5" aria-hidden="true">
          {steps.map((s) => <span key={s} className="inline-block h-2 w-4 rounded-sm" style={{ background: heatFill(s * scale, scale) }} />)}
        </span>
        {fmtGapShort(scale)} pts, square-root scale, every number signed
      </span>
      <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full bg-text" />meets the evidence rule</span>
      <span className="tabular-nums">≡ n: n configs with identical outcomes</span>
    </div>
  )
}

// ---- gap CI whiskers --------------------------------------------------------------------------------------------

export function GapCiChart({ gap, ci }: { gap: number; ci: Record<string, number[]> }) {
  const [ref, width] = useWidth(320)
  const rows = [
    { key: 'L60', label: 'L = 60', note: 'primary' },
    { key: 'L20', label: 'L = 20', note: 'sensitivity' },
    { key: 'L120', label: 'L = 120', note: 'check' },
  ].filter((r) => ci[r.key])
  const labelWidth = 48
  const valueWidth = 124
  const rowHeight = 24
  const axisHeight = 16
  const reach = Math.max(Math.abs(gap), ...rows.flatMap((r) => ci[r.key].map(Math.abs)), 0.01)
  const x = linear([-reach, reach], [labelWidth + 4, Math.max(width - valueWidth - 4, labelWidth + 24)])
  const height = rows.length * rowHeight + axisHeight
  return (
    <div ref={ref}>
      <svg width={width} height={height} role="img" aria-label={`95% confidence intervals of the gap. ${rows.map((r) => `${r.label}: ${fmtCi(ci[r.key])}`).join('. ')}`}>
        <line x1={x(0)} x2={x(0)} y1={0} y2={rows.length * rowHeight} stroke="var(--color-border)" strokeWidth={1} />
        {rows.map((r, i) => {
          const y = i * rowHeight + rowHeight / 2
          const primary = r.key === 'L60'
          const ink = primary ? 'var(--color-text)' : 'var(--color-text-muted)'
          return (
            <g key={r.key}>
              <text x={0} y={y + 4} style={{ fontSize: 11, fill: ink, ...TABULAR }}>{r.label}</text>
              <line x1={x(ci[r.key][0])} x2={x(ci[r.key][1])} y1={y} y2={y} stroke={ink} strokeWidth={2} strokeLinecap="round" />
              <circle cx={x(gap)} cy={y} r={4} fill={ink} stroke="var(--color-bg)" strokeWidth={2} />
              <text x={width} y={y + 4} textAnchor="end" style={{ fontSize: 11, fill: ink, ...TABULAR }}>{fmtCi(ci[r.key])}</text>
            </g>
          )
        })}
        <text x={x(0)} y={height - 2} textAnchor="middle" style={{ ...AXIS_TEXT, ...TABULAR }}>0</text>
      </svg>
    </div>
  )
}

// ---- selection benchmark strip ----------------------------------------------------------------------------------

export function BenchmarkStrip({ benchmark, gap, largestGap, itemName = 'Seed', ariaLabel, tableLabel }: {
  benchmark: number[]
  gap: number
  largestGap: number
  itemName?: string
  ariaLabel?: string
  tableLabel?: string
}) {
  const [ref, width] = useWidth(320)
  const [hover, setHover] = useState<{ seed: number; value: number; x: number } | null>(null)
  const high = Math.max(...benchmark, gap, largestGap, 0.01) * 1.05
  const low = Math.min(...benchmark, gap, 0) * 1.05
  const x = linear([low, high], [8, width - 8])
  const px = benchmark.map((b) => x(b))
  const placed = swarm(px, 10)
  const levels = Math.max(...placed.map((p) => p.level), 0) + 1
  const dotsBase = 12 + levels * 10
  const height = dotsBase + 28

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const mx = e.clientX - box.left
    const nearest = placed.reduce((best, p) => (Math.abs(p.x - mx) < Math.abs(best.x - mx) ? p : best), placed[0])
    if (nearest) setHover({ seed: nearest.index, value: benchmark[nearest.index], x: nearest.x })
  }

  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="img" aria-label={ariaLabel ?? `Each of ${benchmark.length} null seeds' best gap across all configs, largest ${fmtGap(Math.max(...benchmark))}. Selected config ${fmtGap(gap)}.`}>
        <line x1={0} x2={width} y1={dotsBase + 6} y2={dotsBase + 6} stroke="var(--color-grid)" strokeWidth={1} />
        {placed.map((p) => (
          <circle key={p.index} cx={p.x} cy={dotsBase - p.level * 10} r={4} fill={NULL_COLOR} stroke="var(--color-bg)" strokeWidth={2} />
        ))}
        <line x1={x(gap)} x2={x(gap)} y1={4} y2={dotsBase + 10} stroke={STRATEGY_COLOR} strokeWidth={2} strokeLinecap="round" />
        <text x={x(0)} y={height - 2} textAnchor={low < 0 ? 'middle' : 'start'} style={{ ...AXIS_TEXT, ...TABULAR }}>0</text>
        <text x={width - 8} y={height - 2} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>{fmtGapShort(high)} pts</text>
        <rect x={0} y={0} width={width} height={height} fill="transparent" onPointerMove={onMove} onPointerLeave={() => setHover(null)} />
      </svg>
      {hover && (
        <Tooltip x={hover.x} y={dotsBase + 16} width={width}>
          <TooltipRow label={`${itemName} ${hover.seed}`} value={fmtGap(hover.value)} />
        </Tooltip>
      )}
      <ValuesTable
        label={tableLabel ?? "Each null seed's best gap across all configs"}
        head={[itemName, 'Best gap']}
        rows={benchmark.map((b, seed) => [seed, fmtGap(b)])}
      />
    </div>
  )
}

// ---- accounts curve ---------------------------------------------------------------------------------------------

/** What the random baseline is called: "Null" in Pass Lab, plain words on the Eval Lab pages. */
export interface NullWords { mean: string; meanPerSeed: string; perSeed: string; column: string; independent: string }
const NULL_WORDS: NullWords = { mean: 'Null mean', meanPerSeed: 'Null, mean per seed', perSeed: 'Null, per seed', column: 'Null', independent: 'Null, indep.' }

export function AccountsCurve({ detail, words = NULL_WORDS }: { detail: AccountsDetail; words?: NullWords }) {
  const [ref, width] = useWidth(360)
  const rows = accountsRows(detail)
  const [active, setActive] = useState<number | null>(null)
  const m = { top: 8, right: 16, bottom: 36, left: 36 }
  const height = 212
  const x = linear([1, rows.length], [m.left, width - m.right])
  const y = linear([0, 1], [height - m.bottom, m.top])
  const series = (pick: (r: (typeof rows)[number]) => number | null) =>
    linePath(rows.map((r) => {
      const v = pick(r)
      return v === null ? null : { x: x(r.k), y: y(v) }
    }))
  const last = rows[rows.length - 1]
  const row = active === null ? null : rows[active]

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const step = (width - m.left - m.right) / Math.max(rows.length - 1, 1)
    setActive(Math.min(rows.length - 1, Math.max(0, Math.round((e.clientX - box.left - m.left) / step))))
  }
  const onKey = (e: KeyboardEvent<SVGRectElement>) => {
    if (e.key === 'ArrowRight') setActive((a) => Math.min((a ?? -1) + 1, rows.length - 1))
    if (e.key === 'ArrowLeft') setActive((a) => Math.max((a ?? 1) - 1, 0))
  }

  return (
    <div>
      <Legend items={[
        { label: 'Strategy', color: STRATEGY_COLOR },
        { label: words.mean, color: NULL_COLOR },
        { label: 'Independent accounts (strategy, reference)', color: 'var(--color-text-muted)', dashed: true },
      ]} />
      <div ref={ref} className="relative mt-2 rounded has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent-fg">
        <svg width={width} height={height} role="img" aria-label={`Chance of at least one pass within k chained accounts. At ${last?.k} accounts: strategy ${fmtRate(last?.strategy)}, ${words.column.toLowerCase()} ${fmtRate(last?.nullMean)}.`}>
          {evenTicks(1).map((tick) => (
            <g key={tick}>
              <line x1={m.left} x2={width - m.right} y1={y(tick)} y2={y(tick)} stroke="var(--color-grid)" strokeWidth={1} />
              <text x={m.left - 8} y={y(tick) + 4} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>{Math.round(tick * 100)}%</text>
            </g>
          ))}
          {rows.map((r) => (
            <text key={r.k} x={x(r.k)} y={height - m.bottom + 16} textAnchor="middle" style={{ ...AXIS_TEXT, ...TABULAR }}>{r.k}</text>
          ))}
          <text x={width - m.right} y={height - 2} textAnchor="end" style={AXIS_TEXT}>accounts</text>
          <path d={series((r) => r.independent)} fill="none" stroke="var(--color-text-muted)" strokeWidth={1} strokeDasharray="2 4" />
          <path d={series((r) => r.nullMean)} fill="none" stroke={NULL_COLOR} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          <path d={series((r) => r.strategy)} fill="none" stroke={STRATEGY_COLOR} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          {last?.nullMean !== null && last?.nullMean !== undefined && <circle cx={x(last.k)} cy={y(last.nullMean)} r={4} fill={NULL_COLOR} stroke="var(--color-bg)" strokeWidth={2} />}
          {last?.strategy !== null && last?.strategy !== undefined && <circle cx={x(last.k)} cy={y(last.strategy)} r={4} fill={STRATEGY_COLOR} stroke="var(--color-bg)" strokeWidth={2} />}
          {row && <line x1={x(row.k)} x2={x(row.k)} y1={m.top} y2={height - m.bottom} stroke="var(--color-border-hover)" strokeWidth={1} />}
          <rect
            x={0} y={0} width={width} height={height} fill="transparent" tabIndex={0}
            aria-label="Chart readout: use the left and right arrow keys to move between accounts"
            className="outline-none"
            onPointerMove={onMove} onPointerLeave={() => setActive(null)} onKeyDown={onKey}
            onFocus={() => setActive((a) => a ?? 0)} onBlur={() => setActive(null)}
          />
        </svg>
        {row && (
          <Tooltip x={x(row.k)} y={m.top} width={width}>
            <div className="text-text-muted">Within {row.k} account{row.k === 1 ? '' : 's'}</div>
            <TooltipRow label="Strategy" color={STRATEGY_COLOR} value={fmtRate(row.strategy)} />
            <TooltipRow label={words.mean} color={NULL_COLOR} value={fmtRate(row.nullMean)} />
            <TooltipRow label="Independent" color="var(--color-text-muted)" dashed value={fmtRate(row.independent)} />
            <TooltipRow label="Fixed set" value={fmtRate(row.fixedSet)} />
          </Tooltip>
        )}
      </div>
      <ValuesTable
        label="Chance of at least one pass within k accounts"
        head={['Accounts', 'Strategy', words.column, 'Strategy, fixed set', `${words.column}, fixed set`, 'Independent', words.independent]}
        rows={rows.map((r) => [r.k, fmtRate(r.strategy), fmtRate(r.nullMean), fmtRate(r.fixedSet), fmtRate(r.nullFixedSet), fmtRate(r.independent), fmtRate(r.nullIndependent)])}
      />
    </div>
  )
}

// ---- days to pass -----------------------------------------------------------------------------------------------

export function DaysToPass({ detail, words = NULL_WORDS }: {
  detail: Pick<PassLabConfigDetail, 'days_to_pass_hist' | 'null_days_to_pass_hist'>
  words?: NullWords
}) {
  const [ref, width] = useWidth(360)
  const rows = daysRows(detail)
  const [active, setActive] = useState<DaysRow | null>(null)
  const m = { top: 8, right: 8, bottom: 36, left: 32 }
  const height = 212
  const yMax = niceMax(Math.max(...rows.map((r) => Math.max(r.strategy, r.nullMean)), 1))
  const y = linear([0, yMax], [height - m.bottom, m.top])
  const slot = (width - m.left - m.right) / Math.max(rows.length, 1)
  const barWidth = Math.min(Math.max(slot - 2, 1), 24)
  const centre = (day: number) => m.left + (day - 1) * slot + slot / 2
  const hasPasses = rows.some((r) => r.strategy > 0 || r.nullMean > 0)

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const i = Math.floor((e.clientX - box.left - m.left) / slot)
    setActive(rows[Math.min(rows.length - 1, Math.max(0, i))] ?? null)
  }
  const onKey = (e: KeyboardEvent<SVGRectElement>) => {
    const i = active ? active.day - 1 : -1
    if (e.key === 'ArrowRight') setActive(rows[Math.min(i + 1, rows.length - 1)])
    if (e.key === 'ArrowLeft') setActive(rows[Math.max(i - 1, 0)])
  }

  return (
    <div>
      <Legend items={[
        { label: 'Strategy', color: STRATEGY_COLOR, bar: true },
        { label: words.meanPerSeed, color: NULL_COLOR },
      ]} />
      <div ref={ref} className="relative mt-2 rounded has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent-fg">
        {hasPasses ? (
          <svg width={width} height={height} role="img" aria-label={`Attempts that passed, by trading days taken: strategy, and ${words.meanPerSeed.toLowerCase()}`}>
            {niceTicks(yMax).map((tick) => (
              <g key={tick}>
                <line x1={m.left} x2={width - m.right} y1={y(tick)} y2={y(tick)} stroke="var(--color-grid)" strokeWidth={1} />
                <text x={m.left - 8} y={y(tick) + 4} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>{Number.isInteger(tick) ? tick : tick.toFixed(1)}</text>
              </g>
            ))}
            {[1, 15, 30, 45, 60].map((day) => (
              <text key={day} x={centre(day)} y={height - m.bottom + 16} textAnchor="middle" style={{ ...AXIS_TEXT, ...TABULAR }}>{day}</text>
            ))}
            <text x={width - m.right} y={height - 2} textAnchor="end" style={AXIS_TEXT}>trading days</text>
            {rows.map((r) => (
              <path key={r.day} d={barPath(centre(r.day) - barWidth / 2, barWidth, y(r.strategy), y(0))} fill={STRATEGY_COLOR} opacity={active && active.day !== r.day ? 0.6 : 1} />
            ))}
            <path d={linePath(rows.map((r) => ({ x: centre(r.day), y: y(r.nullMean) })))} fill="none" stroke={NULL_COLOR} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {active && <line x1={centre(active.day)} x2={centre(active.day)} y1={m.top} y2={height - m.bottom} stroke="var(--color-border-hover)" strokeWidth={1} />}
            <rect
              x={0} y={0} width={width} height={height} fill="transparent" tabIndex={0}
              aria-label="Chart readout: use the left and right arrow keys to move between days"
              className="outline-none"
              onPointerMove={onMove} onPointerLeave={() => setActive(null)} onKeyDown={onKey}
              onFocus={() => setActive((a) => a ?? rows[0])} onBlur={() => setActive(null)}
            />
          </svg>
        ) : (
          <div style={{ height }} className="flex items-center text-xs text-text-muted">No attempt passed, so there is nothing to show.</div>
        )}
        {active && (
          <Tooltip x={centre(active.day)} y={m.top} width={width}>
            <div className="text-text-muted">Passed on day {active.day}</div>
            <TooltipRow label="Strategy" color={STRATEGY_COLOR} value={String(active.strategy)} />
            <TooltipRow label={words.perSeed} color={NULL_COLOR} value={active.nullMean.toFixed(1)} />
          </Tooltip>
        )}
      </div>
      <ValuesTable
        label="Attempts that passed, by trading days taken"
        head={['Day', 'Strategy', words.perSeed]}
        rows={rows.filter((r) => r.strategy > 0 || r.nullMean > 0).map((r) => [r.day, r.strategy, r.nullMean.toFixed(1)])}
      />
    </div>
  )
}

// ---- fail split -------------------------------------------------------------------------------------------------

function SplitBar({ label, parts }: { label: string; parts: { key: string; label: string; share: number; color: string }[] }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-14 shrink-0 text-xs text-text-muted">{label}</span>
      <div className="flex h-2 flex-1 gap-0.5 overflow-hidden rounded-full bg-surface-2" role="img" aria-label={`${label}: ${parts.map((p) => `${p.label} ${fmtRate(p.share)}`).join(', ')}`}>
        {parts.filter((p) => p.share > 0).map((p) => (
          <div key={p.key} title={`${p.label}: ${fmtRate(p.share)}`} style={{ width: `${p.share * 100}%`, background: p.color }} />
        ))}
      </div>
    </div>
  )
}

export function FailSplit({ detail }: { detail: PassLabConfigDetail }) {
  const parts = failParts(detail)
  return (
    <div>
      <div className="flex flex-col gap-2">
        <SplitBar label="Strategy" parts={parts.map((p) => ({ key: p.key, label: p.label, share: p.strategy, color: p.color }))} />
        <SplitBar label="Null" parts={parts.map((p) => ({ key: p.key, label: p.label, share: p.nullShare, color: p.color }))} />
      </div>
      <table className="mt-3 w-full text-xs">
        <thead>
          <tr>
            <th scope="col" className="py-1 text-left text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted">Outcome</th>
            <th scope="col" className="py-1 text-right text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted">Strategy</th>
            <th scope="col" className="py-1 text-right text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted">Null</th>
          </tr>
        </thead>
        <tbody>
          {parts.map((p) => (
            <tr key={p.key}>
              <td className="py-1 text-text-muted">
                <span className="mr-2 inline-block h-2 w-2 rounded-sm" style={{ background: p.color }} />
                {p.label}
              </td>
              <td className="num py-1 text-text">{fmtRate(p.strategy)}</td>
              <td className="num py-1 text-text">{fmtRate(p.nullShare)}</td>
            </tr>
          ))}
          <tr>
            <td className="py-1 text-text-muted"><span className="mr-2 inline-block h-2 w-2" />of which: target hit, consistency never met</td>
            <td className="num py-1 text-text-muted">{fmtRate(detail.fail_split.timeout_target_hit)}</td>
            <td className="num py-1 text-text-muted">{fmtRate(detail.null_fail_split.timeout_target_hit)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}
