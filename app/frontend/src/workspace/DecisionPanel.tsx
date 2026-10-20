// FXR_V2_SPEC.md section 8 (G10b): the decision panel. Clicking a marker on the chart opens the
// engine's full record of that decision: what the strategy saw at the bar, what it did and why,
// the levels (also drawn on the chart while this is open), and the trade it became. Everything
// shown is the record's own -- nothing here is computed.
import { useEffect, useRef } from 'react'
import { X } from 'lucide-react'
import type { DecisionRecord } from '../api/types'
import { POPOVER_SHELL } from '../components/popoverStyles'
import {
  exitName,
  executionSummary,
  formatInputValue,
  kindName,
  legName,
  levelsFor,
  sessionName,
} from '../chart/decisions'
import { fmtSignedUsd } from '../chart/orderEntry'
import { fmtEtLongDateTime } from '../timeFormat'
import { fmtPrice } from '../format'

export interface DecisionPanelProps {
  record: DecisionRecord
  instrument: string
  // False until the full record (with its inputs) has arrived.
  loading?: boolean
  onClose: () => void
  // The panel sits on the side away from the marker (the marker is never under it); the right
  // side stays clear of the price axis.
  side?: 'left' | 'right'
  // The journaled trade this decision became (an entry once it has closed, or its exit).
  onOpenTrade: (tradeId: number) => void
}

export default function DecisionPanel({ record, instrument, loading = false, onClose, onOpenTrade, side = 'left' }: DecisionPanelProps) {
  const ref = useRef<HTMLDivElement>(null)
  const price = (p: number) => fmtPrice(p, instrument)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const execution = executionSummary(record, price)
  const levels = levelsFor(record)
  const used = record.inputs.filter((i) => i.used)
  const context = record.inputs.filter((i) => !i.used)
  const order = record.order
  const exit = record.exit
  const tradeReady = record.trade_id !== null
  const tradeOpen = record.kind === 'entry' && record.execution?.status === 'filled' && !tradeReady

  return (
    <div
      ref={ref}
      role="dialog"
      aria-label="Decision"
      // Keys typed here are the panel's: the workspace's single-key trading hotkeys must not fire.
      onKeyDown={(e) => {
        if (e.key !== 'Tab' && e.key !== 'Escape') e.stopPropagation()
      }}
      className={`${POPOVER_SHELL} absolute ${side === 'left' ? 'left-3' : 'right-20'} top-12 z-20 flex max-h-[calc(100%-60px)] w-80 flex-col`}
    >
      <div className="flex items-start justify-between gap-2 px-3 pt-3">
        <span className="micro-label">
          {kindName(record.kind)} · {legName(record.leg)} · {sessionName(record.session)}
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close decision"
          className="-mr-1 -mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded text-text-muted hover:bg-surface-2-hover hover:text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg"
        >
          <X size={14} aria-hidden />
        </button>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-3 pb-3 pt-2">
        <div className="flex flex-col gap-1">
          <p className="text-[13px] leading-snug text-text">{record.label}</p>
          <p className="tabular-nums text-text-muted">
            Bar of {fmtEtLongDateTime(record.time)}
            {record.kind !== 'exit' && ' · decided on its close'}
          </p>
          {execution && <p className="text-text-muted">{execution}</p>}
        </div>

        {order && (
          <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
            <dt className="text-text-muted">Order</dt>
            <dd className="text-right tabular-nums text-text">
              {String(order.side)} {String(order.contracts)} at the next open
            </dd>
            <dt className="text-text-muted">Stop / target</dt>
            <dd className="text-right tabular-nums text-text">
              {Number(order.sl_points).toFixed(2)} pt / {Number(order.tp_points).toFixed(2)} pt ({String(order.rr)}R)
            </dd>
          </dl>
        )}

        {exit && (
          <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
            <dt className="text-text-muted">Exit</dt>
            <dd className="text-right text-text">{exitName(exit.exit_type)}</dd>
            {exit.entry_price !== null && (
              <>
                <dt className="text-text-muted">Entry</dt>
                <dd className="text-right tabular-nums text-text">{price(exit.entry_price)}</dd>
              </>
            )}
            <dt className="text-text-muted">Exit price</dt>
            <dd className="text-right tabular-nums text-text">{price(exit.exit_price)}</dd>
            {exit.points !== null && (
              <>
                <dt className="text-text-muted">Move</dt>
                <dd className={`text-right tabular-nums ${exit.points >= 0 ? 'text-positive-fg' : 'text-negative-fg'}`}>
                  {exit.points >= 0 ? '+' : ''}
                  {exit.points.toFixed(2)} pt
                </dd>
              </>
            )}
            {exit.pnl_usd !== null && (
              <>
                <dt className="text-text-muted">Net P&amp;L</dt>
                <dd className={`text-right tabular-nums ${exit.pnl_usd >= 0 ? 'text-positive-fg' : 'text-negative-fg'}`}>
                  {fmtSignedUsd(exit.pnl_usd)}
                </dd>
              </>
            )}
          </dl>
        )}

        {record.kind !== 'exit' && (
          <section className="flex flex-col gap-1" aria-label="What it saw">
            <h3 className="micro-label">What it saw</h3>
            {loading && record.inputs.length === 0 ? (
              <p className="text-text-muted">Loading…</p>
            ) : (
              <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
                {used.map((i) => (
                  <Row key={i.key} label={i.label} value={formatInputValue(i, price)} />
                ))}
              </dl>
            )}
            {context.length > 0 && (
              <details className="text-text-muted">
                <summary className="cursor-pointer hover:text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg">
                  Context, not read by the rule
                </summary>
                <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 pt-1">
                  {context.map((i) => (
                    <Row key={i.key} label={i.label} value={formatInputValue(i, price)} muted />
                  ))}
                </dl>
              </details>
            )}
          </section>
        )}

        {levels.length > 0 && (
          <section className="flex flex-col gap-1" aria-label="Levels on the chart">
            <h3 className="micro-label">Levels on the chart</h3>
            <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1">
              {levels.map((l) => (
                <Row key={l.key} label={l.label} value={price(l.price)} />
              ))}
            </dl>
          </section>
        )}

        {(tradeReady || tradeOpen) && (
          tradeReady ? (
            <button
              type="button"
              onClick={() => onOpenTrade(record.trade_id as number)}
              className="h-7 w-full rounded bg-surface px-2 text-left text-text hover:bg-surface-2-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg"
            >
              Open the trade in the journal
            </button>
          ) : (
            <span className="text-text-muted">The trade is open: it reaches the journal when it closes.</span>
          )
        )}
      </div>
    </div>
  )
}

function Row({ label, value, muted = false }: { label: string; value: string; muted?: boolean }) {
  return (
    <>
      <dt className="text-text-muted">{label}</dt>
      <dd className={`text-right tabular-nums ${muted ? 'text-text-muted' : 'text-text'}`}>{value}</dd>
    </>
  )
}
