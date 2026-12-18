// The Eval Lab's two own charts: the risk-by-target heatmap and the sample attempt. The accounts curve and the
// days-to-pass bars are Pass Lab's (passlab/charts.tsx), which take the same field names. Hand-written SVG, every chart
// has its values in a table or in aria-labels, and every number printed here is the API's.
import { useState, type KeyboardEvent } from 'react'
import type { EvalLabGridRow, EvalLabSample, EvalLabSizing } from '../api/types'
import { Legend, Tooltip, TooltipRow, ValuesTable, useWidth } from '../passlab/charts'
import {
  fmtCi, fmtGap, fmtGapShort, fmtRate, heatFill, linePath, linear,
} from '../passlab/views'
import { describeRow, fmtUsd, labGapClass, sampleSentence, sizeLabel, targetLabel, type LabHeatGrid } from './views'

const AXIS_TEXT = { fontSize: 11, fill: 'var(--color-text-muted)' } as const
const TABULAR = { fontVariantNumeric: 'tabular-nums' } as const
const NEUTRAL = 'var(--color-surface-2)'   // heatFill's colour for a gap that rounds to nothing

// ---- gap heatmap ------------------------------------------------------------------------------------------------

export function LabHeatmap({ grid, sizing, scale, ciKey, selectedId, onSelect }: {
  grid: LabHeatGrid
  sizing: EvalLabSizing
  scale: number
  ciKey: string
  selectedId: string | null
  onSelect: (row: EvalLabGridRow) => void
}) {
  const [ref, width] = useWidth(520)
  const [hover, setHover] = useState<{ row: EvalLabGridRow; x: number; y: number } | null>(null)
  const margin = { left: 56, top: 28 }
  // One tab stop for the whole grid (the selected cell, else the first); the arrow keys move between cells.
  const first = grid.cells.flat().find((c) => c !== null) ?? null
  const stop = selectedId ?? first?.id ?? null
  const cellHeight = 48
  const gap = 4
  const cellWidth = Math.max((width - margin.left) / Math.max(grid.sizes.length, 1), 40)
  const height = margin.top + grid.targets.length * cellHeight

  const press = (e: KeyboardEvent<SVGGElement>, row: EvalLabGridRow, r: number, c: number) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onSelect(row)
      return
    }
    const step = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] }[e.key]
    if (!step) return
    e.preventDefault()
    // the next config in that direction, skipping empty cells
    for (let rr = r + step[0], cc = c + step[1]; rr >= 0 && rr < grid.cells.length && cc >= 0 && cc < grid.sizes.length; rr += step[0], cc += step[1]) {
      if (grid.cells[rr][cc]) {
        e.currentTarget.ownerSVGElement?.querySelector<SVGGElement>(`[data-cell="${rr}-${cc}"]`)?.focus()
        return
      }
    }
  }

  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="group" aria-label="Pass-rate gap against random entries, by size and target, at the selected settings">
        {grid.sizes.map((size, c) => (
          <text key={size} x={margin.left + c * cellWidth + cellWidth / 2} y={16} textAnchor="middle" style={{ ...AXIS_TEXT, ...TABULAR }}>
            {sizing === 'risk' ? sizeLabel(sizing, size) : String(size)}
          </text>
        ))}
        {grid.targets.map((target, r) => (
          <text key={String(target)} x={margin.left - 12} y={margin.top + r * cellHeight + cellHeight / 2 + 4} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>
            {targetLabel(target)}
          </text>
        ))}
        {grid.cells.map((cells, r) =>
          cells.map((row, c) => {
            if (!row) return null
            const x = margin.left + c * cellWidth
            const y = margin.top + r * cellHeight
            const selected = row.id === selectedId
            const fill = heatFill(row.gap, scale)
            return (
              <g
                key={row.id}
                role="button"
                data-cell={`${r}-${c}`}
                tabIndex={row.id === stop ? 0 : -1}
                aria-pressed={selected}
                aria-label={`${describeRow(row, sizing)}: gap ${fmtGap(row.gap)}${row.evidence ? ', meets the evidence rule' : ''}`}
                className="group cursor-pointer outline-none"
                onClick={() => onSelect(row)}
                onKeyDown={(e) => press(e, row, r, c)}
                onPointerMove={(e) => {
                  const box = e.currentTarget.ownerSVGElement?.getBoundingClientRect()
                  const py = e.clientY - (box?.top ?? 0)
                  setHover({ row, x: e.clientX - (box?.left ?? 0), y: py > height - 120 ? Math.max(py - 168, 0) : py + 16 })
                }}
                onPointerLeave={() => setHover(null)}
                onFocus={() => setHover({ row, x, y: y + cellHeight > height - 120 ? Math.max(y - 168, 0) : y + cellHeight })}
                onBlur={() => setHover(null)}
              >
                <rect
                  x={x + gap / 2} y={y + gap / 2} width={cellWidth - gap} height={cellHeight - gap} rx={8}
                  fill={fill}
                  stroke={selected ? 'var(--color-text)' : fill === NEUTRAL ? 'var(--color-border)' : 'transparent'}
                  strokeWidth={2}
                  className={`transition-[stroke] duration-150 ${selected ? '' : 'group-hover:stroke-[var(--color-border-hover)] group-active:stroke-[var(--color-text-muted)]'}`}
                />
                <rect
                  x={x + 5} y={y + 5} width={cellWidth - 10} height={cellHeight - 10} rx={5}
                  fill="none" stroke="var(--color-text)" strokeWidth={2} className="opacity-0 group-focus-visible:opacity-100"
                />
                <text x={x + cellWidth / 2} y={y + (row.duplicates > 1 ? 22 : 28)} textAnchor="middle" style={{ fontSize: 13, fill: 'var(--color-text)', ...TABULAR }}>
                  {fmtGapShort(row.gap)}
                </text>
                {row.duplicates > 1 && (
                  <text x={x + cellWidth / 2} y={y + 36} textAnchor="middle" style={{ fontSize: 11, fill: 'var(--color-text)', ...TABULAR }}>≡ {row.duplicates}</text>
                )}
                {row.evidence && <circle cx={x + cellWidth - 12} cy={y + 12} r={4} fill="var(--color-text)" stroke="var(--lab-canvas)" strokeWidth={2} />}
              </g>
            )
          }),
        )}
      </svg>
      {hover && (
        <Tooltip x={hover.x} y={hover.y} width={width}>
          <div className={`font-medium tabular-nums ${labGapClass(hover.row)}`}>{fmtGap(hover.row.gap)}</div>
          <div className="text-text-muted">{describeRow(hover.row, sizing)}</div>
          {hover.row.gap_ci[ciKey] && <div className="mt-1 tabular-nums text-text">95% CI {fmtCi(hover.row.gap_ci[ciKey])}</div>}
          <TooltipRow label="Strategy" value={fmtRate(hover.row.pass_rate)} />
          <TooltipRow label="Random entries" value={fmtRate(hover.row.null_pass_rate)} />
          {hover.row.duplicates > 1 && <div className="text-text-muted">{`≡ ${hover.row.duplicates} configs with identical outcomes`}</div>}
        </Tooltip>
      )}
    </div>
  )
}

export function LabHeatLegend({ scale }: { scale: number }) {
  const steps = [-1, -0.5, 0, 0.5, 1]
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-text-muted">
      <span className="flex items-center gap-2 tabular-nums">
        {fmtGapShort(-scale)}
        <span className="flex gap-1" aria-hidden="true">
          {steps.map((s) => <span key={s} className="inline-block h-2 w-4 rounded-full" style={{ background: heatFill(s * scale, scale), boxShadow: s === 0 ? 'inset 0 0 0 1px var(--color-border)' : undefined }} />)}
        </span>
        {fmtGapShort(scale)} points of pass rate above random
      </span>
      <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-full bg-text" />meets the evidence rule</span>
      <span className="tabular-nums">≡ n: n configs with identical outcomes</span>
    </div>
  )
}

// ---- one sample attempt against the loss floor --------------------------------------------------------------------

/** Round dollar ticks inside [lo, hi]: steps of 1, 2 or 5 times a power of ten, about four of them. */
function dollarTicks(lo: number, hi: number): number[] {
  const raw = (hi - lo) / 4 || 1
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 2, 5, 10].find((m) => m * magnitude >= raw) ?? 10) * magnitude
  const out: number[] = []
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) out.push(t)
  return out
}

const BALANCE_COLOR = 'var(--color-accent)'
const FLOOR_COLOR = 'var(--color-negative-fg)'
const TARGET_COLOR = 'var(--color-text-muted)'

interface Point { day: number; date: string; balance: number; floor: number }

function points(sample: EvalLabSample): Point[] {
  const start: Point = { day: 0, date: sample.start_date, balance: sample.start_balance, floor: sample.initial_floor }
  // The floor the engine reports after a day's close is the floor the NEXT day trades against.
  return [start, ...sample.days.map((d, i) => ({ day: i + 1, date: d.date, balance: d.end_balance, floor: d.floor_after }))]
}

export function SampleAttemptChart({ sample }: { sample: EvalLabSample }) {
  const [ref, width] = useWidth(520)
  const rows = points(sample)
  const [active, setActive] = useState<number | null>(null)
  const m = { top: 12, right: 16, bottom: 40, left: 64 }
  const height = 260
  const lo = Math.min(...rows.map((r) => Math.min(r.balance, r.floor)))
  const hi = Math.max(sample.target_balance, ...rows.map((r) => r.balance))
  const span = hi - lo || 1
  const x = linear([0, Math.max(rows.length - 1, 1)], [m.left, width - m.right])
  const y = linear([lo - span * 0.04, hi + span * 0.04], [height - m.bottom, m.top])
  const last = rows[rows.length - 1]
  const point = active === null ? null : rows[active]

  // The floor is a step: it holds through a day and moves after the close.
  const floorSteps: ({ x: number; y: number } | null)[] = []
  rows.forEach((r, i) => {
    floorSteps.push({ x: x(r.day), y: y(r.floor) })
    if (i < rows.length - 1) floorSteps.push({ x: x(rows[i + 1].day), y: y(r.floor) })
  })

  const ticks = dollarTicks(lo, hi)
  const move = (e: KeyboardEvent<SVGRectElement>) => {
    if (e.key === 'ArrowRight') setActive((a) => Math.min((a ?? -1) + 1, rows.length - 1))
    if (e.key === 'ArrowLeft') setActive((a) => Math.max((a ?? 1) - 1, 0))
  }
  const dayTicks = [0, Math.round((rows.length - 1) / 2), rows.length - 1].filter((d, i, all) => all.indexOf(d) === i)

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Legend items={[
          { label: 'End-of-day balance', color: BALANCE_COLOR },
          { label: 'Loss limit (trailing floor)', color: FLOOR_COLOR },
          { label: 'Profit target', color: TARGET_COLOR, dashed: true },
        ]} />
        <span className="text-xs tabular-nums text-text-muted">{sampleSentence(sample.status, sample.fail_reason, sample.days.length)}</span>
      </div>
      <div ref={ref} className="relative mt-2 rounded has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent-fg">
        <svg
          width={width} height={height} role="img"
          aria-label={`Sample ${sample.outcome} attempt starting ${sample.start_date}, end-of-day balance against the loss limit. ${sampleSentence(sample.status, sample.fail_reason, sample.days.length)}. Ending balance ${fmtUsd(last.balance)}.`}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line x1={m.left} x2={width - m.right} y1={y(t)} y2={y(t)} stroke="var(--color-grid)" strokeWidth={1} />
              <text x={m.left - 8} y={y(t) + 4} textAnchor="end" style={{ ...AXIS_TEXT, ...TABULAR }}>{fmtUsd(t)}</text>
            </g>
          ))}
          {dayTicks.map((d) => (
            <text key={d} x={x(d)} y={height - m.bottom + 16} textAnchor={d === 0 ? 'start' : d === rows.length - 1 ? 'end' : 'middle'} style={{ ...AXIS_TEXT, ...TABULAR }}>
              {d === 0 ? `start ${rows[0].date}` : `day ${d}`}
            </text>
          ))}
          <text x={width - m.right} y={height - 2} textAnchor="end" style={AXIS_TEXT}>trading days (end of day)</text>
          <line x1={m.left} x2={width - m.right} y1={y(sample.target_balance)} y2={y(sample.target_balance)} stroke={TARGET_COLOR} strokeWidth={1} strokeDasharray="2 4" />
          <path d={linePath(floorSteps)} fill="none" stroke={FLOOR_COLOR} strokeWidth={2} strokeLinejoin="round" />
          <path d={linePath(rows.map((r) => ({ x: x(r.day), y: y(r.balance) })))} fill="none" stroke={BALANCE_COLOR} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          <circle cx={x(last.day)} cy={y(last.balance)} r={4} fill={BALANCE_COLOR} stroke="var(--lab-canvas)" strokeWidth={2} />
          {point && <line x1={x(point.day)} x2={x(point.day)} y1={m.top} y2={height - m.bottom} stroke="var(--color-border-hover)" strokeWidth={1} />}
          <rect
            x={0} y={0} width={width} height={height} fill="transparent" tabIndex={0}
            aria-label="Chart readout: use the left and right arrow keys to move between days"
            className="outline-none"
            onPointerMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect()
              const step = (width - m.left - m.right) / Math.max(rows.length - 1, 1)
              setActive(Math.min(rows.length - 1, Math.max(0, Math.round((e.clientX - box.left - m.left) / step))))
            }}
            onPointerLeave={() => setActive(null)} onKeyDown={move}
            onFocus={() => setActive((a) => a ?? 0)} onBlur={() => setActive(null)}
          />
        </svg>
        {point && (
          <Tooltip x={x(point.day)} y={m.top} width={width}>
            <div className="text-text-muted">{point.day === 0 ? 'Start' : `Day ${point.day}`} · {point.date}</div>
            <TooltipRow label="Balance" color={BALANCE_COLOR} value={fmtUsd(point.balance)} />
            <TooltipRow label="Loss limit" color={FLOOR_COLOR} value={fmtUsd(point.floor)} />
            <TooltipRow label="To the limit" value={fmtUsd(point.balance - point.floor)} />
          </Tooltip>
        )}
      </div>
      <ValuesTable
        label="End-of-day balance and loss limit by trading day"
        head={['Day', 'Date', 'Balance', 'Loss limit', 'Day P&L']}
        rows={sample.days.map((d, i) => [i + 1, d.date, fmtUsd(d.end_balance), fmtUsd(d.floor_after), fmtUsd(d.daily_pnl)])}
      />
    </div>
  )
}
