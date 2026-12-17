// Small shared pieces of the Eval Lab pages: pills, stat cards, badges, the pinned caveat. Flat surfaces, one accent,
// tabular numbers (DESIGN_LANGUAGE.md sections 2, 3 and 11).
import { useState, type ReactNode } from 'react'
import { Info } from 'lucide-react'
import Skeleton from '../components/Skeleton'
import type { FunnelBadge } from './views'

export const FOCUS = 'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-accent-fg'
export const MICRO = 'text-[11px] font-medium uppercase tracking-[0.04em] text-text-muted'

export function Pill({ selected, onClick, children, disabled, title }: {
  selected: boolean
  onClick: () => void
  children: ReactNode
  disabled?: boolean
  title?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={selected}
      disabled={disabled}
      title={title}
      className={`h-7 rounded-full px-3 text-xs tabular-nums transition-colors duration-150 motion-reduce:transition-none disabled:cursor-not-allowed disabled:opacity-40 ${FOCUS} ${
        selected
          ? 'bg-accent/15 text-accent-fg ring-1 ring-inset ring-accent/60 hover:bg-accent/25 active:bg-accent/30'
          : 'bg-surface-2 text-text-muted hover:bg-surface-2-hover hover:text-text active:bg-border'
      }`}
    >
      {children}
    </button>
  )
}

/** Several values of one setting to sweep: toggle presets in and out, and add a number of your own. */
export function PillGroup({ label, values, selected, format, onToggle, onAdd, hint }: {
  label: string
  values: readonly number[]
  selected: readonly number[]
  format: (value: number) => string
  onToggle: (value: number) => void
  onAdd?: (value: number) => void
  hint?: string
}) {
  const [draft, setDraft] = useState('')
  const add = () => {
    const value = Number(draft)
    if (draft.trim() !== '' && Number.isFinite(value) && value > 0) {
      onAdd?.(value)
      setDraft('')
    }
  }
  return (
    <div role="group" aria-label={label}>
      <div className="flex items-baseline justify-between">
        <span className={MICRO}>{label}</span>
        {hint && <span className="text-[11px] text-text-muted">{hint}</span>}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {values.map((v) => (
          <Pill key={v} selected={selected.includes(v)} onClick={() => onToggle(v)}>{format(v)}</Pill>
        ))}
        {onAdd && (
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') add() }}
            onBlur={add}
            inputMode="decimal"
            placeholder="add"
            aria-label={`Add a value to ${label}`}
            className={`h-7 w-14 rounded-full bg-transparent px-3 text-xs tabular-nums text-text placeholder:text-text-muted ring-1 ring-inset ring-border focus:ring-accent ${FOCUS}`}
          />
        )}
      </div>
    </div>
  )
}

export function Segmented<T extends string | number | boolean | null>({ label, value, options, onChange }: {
  label: string
  value: T
  options: { value: T; label: string }[]
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex items-center gap-1 rounded-full bg-surface-2/60 p-1">
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          onClick={() => onChange(o.value)}
          aria-pressed={value === o.value}
          className={`h-6 min-w-6 rounded-full px-3 text-xs tabular-nums transition-colors duration-150 motion-reduce:transition-none ${FOCUS} ${
            value === o.value ? 'bg-accent/15 text-accent-fg hover:bg-accent/25 active:bg-accent/30' : 'text-text-muted hover:bg-surface-2-hover hover:text-text active:bg-border'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function StatCard({ label, value, note, tone }: { label: string; value: string | null; note?: ReactNode; tone?: string }) {
  return (
    <div className="lab-card min-w-0 p-4">
      <div className={MICRO}>{label}</div>
      {value === null ? (
        <>
          <Skeleton className="mt-2 h-[26px] w-24" />
          <Skeleton className="mt-2 h-4 w-40" />
        </>
      ) : (
        <>
          <div className={`mt-2 text-[24px] font-semibold leading-[1.1] tabular-nums ${tone ?? 'text-text'}`}>{value}</div>
          {note && <div className="mt-2 text-xs tabular-nums text-text-muted">{note}</div>}
        </>
      )}
    </div>
  )
}

export function StatusBadge({ badge, title }: { badge: FunnelBadge; title?: string }) {
  const tone = {
    active: 'bg-accent/15 text-accent-fg',
    killed: 'bg-surface-2 text-text-muted',
    unlogged: 'bg-warning/15 text-warning',
  }[badge.tone]
  return <span title={title} className={`inline-flex h-6 items-center rounded-full px-3 text-xs ${tone}`}>{badge.text}</span>
}

/** Pinned above the results, never collapsible: the best-of-N caveat travels with every table (API's own text). */
export function CaveatBar({ text }: { text: string }) {
  return (
    <div role="note" className="sticky top-0 z-20 flex items-start gap-2 bg-[color-mix(in_srgb,var(--color-warning)_15%,var(--lab-canvas))] px-6 py-2" data-testid="caveat-bar">
      <Info size={16} className="shrink-0 text-[var(--color-warning-fg)]" aria-hidden="true" />
      <p className="text-xs leading-[1.4] text-text">{text}</p>
    </div>
  )
}

export function Section({ title, note, children, actions }: { title: string; note?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="lab-card min-w-0 p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-[13px] font-medium text-text">{title}</h2>
          {note && <p className="mt-1 text-xs text-text-muted">{note}</p>}
        </div>
        {actions}
      </div>
      <div className="mt-4">{children}</div>
    </section>
  )
}
