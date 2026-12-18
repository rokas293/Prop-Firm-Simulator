// The "eval ticket": the sweep to run, laid out like an order ticket. It sends the API a spec and shows the API's
// answers (the config count, the reason it cannot run yet, the job's progress). It decides nothing itself.
import { useId, useState } from 'react'
import type { EvalLabJob, EvalLabPreview, EvalLabStrategy } from '../api/types'
import { fmtRisk } from '../passlab/views'
import { CodeTag, FOCUS, MICRO, Pill, PillGroup } from './ui'
import {
  MIN_SEEDS, PRESETS, jobView, pillValues, previewLine, sizeAxisName, sizeLabel, targetLabel, ticketProblem, toggled, type Ticket,
} from './views'

const NUMBER_INPUT = `h-8 w-full rounded-full bg-surface-2 px-3 text-xs tabular-nums text-text hover:bg-surface-2-hover ${FOCUS}`

function NumberField({ label, value, min, onChange }: { label: string; value: number; min: number; onChange: (value: number) => void }) {
  return (
    <label className="block">
      <span className={MICRO}>{label}</span>
      <input
        type="number" min={min} step={1} value={Number.isNaN(value) ? '' : value}
        onChange={(e) => onChange(e.target.valueAsNumber)}
        className={`mt-2 ${NUMBER_INPUT}`}
      />
    </label>
  )
}

export default function EvalTicket({
  strategy, symbol, dataVersion, ticket, onChange, preview, previewError, job, starting, startError, onRun, onCancel,
}: {
  strategy: EvalLabStrategy
  symbol: string
  dataVersion: number
  ticket: Ticket
  onChange: (ticket: Ticket) => void
  preview: EvalLabPreview | undefined
  previewError: string | null
  job: EvalLabJob | undefined
  starting: boolean
  startError: string | null
  onRun: () => void
  onCancel: () => void
}) {
  const dims = new Set(strategy.dimensions)
  const problem = ticketProblem(strategy, ticket)
  const view = job ? jobView(job) : null
  const running = view?.active ?? false
  const blocked = problem ?? previewError ?? preview?.reason ?? null
  const disabled = running || starting || problem !== null || previewError !== null || !preview || preview.needs_parity
  const reasonId = useId()
  const [copied, setCopied] = useState(false)
  const set = (change: Partial<Ticket>) => onChange({ ...ticket, ...change })

  const copySpec = () => {
    if (!preview) return
    void navigator.clipboard?.writeText(JSON.stringify(preview.spec, null, 2)).then(() => setCopied(true))
  }

  return (
    <div data-testid="eval-ticket">
      <div className="flex items-baseline justify-between">
        <h2 className="text-[13px] font-medium text-text">Evaluation ticket</h2>
        <span className="text-xs tabular-nums text-text-muted">{symbol} · data v{dataVersion}</span>
      </div>
      <p className="mt-1 text-xs text-text-muted">{strategy.name} <CodeTag code={strategy.code} /> on the Topstep $50K Combine, in-sample.</p>

      <div className="mt-4 flex flex-col gap-4">
        <PillGroup
          label={sizeAxisName(strategy.sizing)}
          values={pillValues(strategy.sizing === 'risk' ? PRESETS.risk : PRESETS.contracts, ticket.sizes)}
          selected={ticket.sizes}
          format={(v) => (strategy.sizing === 'risk' ? fmtRisk(v) : sizeLabel('contracts', v))}
          onToggle={(v) => set({ sizes: toggled(ticket.sizes, v) })}
          onAdd={(v) => set({ sizes: [...new Set([...ticket.sizes, v])] })}
        />
        {dims.has('target_r') && (
          <PillGroup
            label="Target"
            values={pillValues(PRESETS.target, ticket.targets)}
            selected={ticket.targets}
            format={(v) => targetLabel(v)}
            onToggle={(v) => set({ targets: toggled(ticket.targets, v) })}
            onAdd={(v) => set({ targets: [...new Set([...ticket.targets, v])] })}
            hint="reward : risk"
          />
        )}
        {dims.has('max_trades') && (
          <PillGroup
            label="Trades a day"
            values={pillValues(PRESETS.maxTrades, ticket.maxTrades)}
            selected={ticket.maxTrades}
            format={(v) => String(v)}
            onToggle={(v) => set({ maxTrades: toggled(ticket.maxTrades, v) })}
          />
        )}
        {dims.has('session_arm') && (
          <div role="group" aria-label="Session">
            <span className={MICRO}>Session</span>
            <div className="mt-2 flex flex-wrap gap-2">
              {PRESETS.sessionArm.map((arm) => (
                <Pill key={arm} selected={ticket.sessionArm.includes(arm)} onClick={() => set({ sessionArm: toggled(ticket.sessionArm, arm) })}>
                  {arm === 'first_signal' ? 'First signal' : 'NY open only'}
                </Pill>
              ))}
            </div>
          </div>
        )}
        <div role="group" aria-label="Daily loss limit">
          <span className={MICRO}>Daily loss limit</span>
          <div className="mt-2 flex gap-2">
            <Pill selected={ticket.dllOn.includes(true)} onClick={() => set({ dllOn: toggled(ticket.dllOn, true) })}>DLL on</Pill>
            <Pill selected={ticket.dllOn.includes(false)} onClick={() => set({ dllOn: toggled(ticket.dllOn, false) })}>DLL off</Pill>
          </div>
        </div>
        <div role="group" aria-label="Consistency rule">
          <span className={MICRO}>Consistency</span>
          <div className="mt-2 flex gap-2">
            {PRESETS.consistency.map((c) => (
              <Pill key={c} selected={ticket.consistency.includes(c)} onClick={() => set({ consistency: toggled(ticket.consistency, c) })}>
                {Math.round(c * 100)}%
              </Pill>
            ))}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <NumberField label="Random seeds" value={ticket.seeds} min={MIN_SEEDS} onChange={(v) => set({ seeds: v })} />
          <NumberField label="Days per attempt" value={ticket.horizonDays} min={2} onChange={(v) => set({ horizonDays: v })} />
        </div>
      </div>

      {/* How to clear a parity block: above the pinned footer, so the reason stays right beside the button. */}
      {preview?.needs_parity && preview.parity_command && (
        <div className="mt-4 text-xs leading-[1.4] text-text-muted">
          <p>Before this can run, save the spec as <span className="tabular-nums text-text">spec.json</span>, then run:</p>
          <code className="mt-1 block rounded bg-surface-2 px-2 py-1 text-[11px] text-text">{preview.parity_command}</code>
          <button type="button" onClick={copySpec} className={`mt-2 h-6 min-w-6 rounded-full px-2 text-xs text-accent-fg hover:underline ${FOCUS}`}>
            {copied ? 'Copied the spec' : 'Copy the spec'}
          </button>
        </div>
      )}

      {/* The reason travels with the button: both stay pinned to the bottom of the ticket. */}
      <div className="sticky bottom-0 -mx-4 mt-4 bg-surface px-4 pb-4 pt-3">
      <div id={reasonId} className="mb-3 text-xs leading-[1.4]" aria-live="polite">
        {blocked
          ? <p className="text-warning">{blocked}</p>
          : <p className="text-text-muted">{preview ? previewLine(preview) : 'Checking what this would run…'}</p>}
        {startError && <p className="mt-1 text-warning">{startError}</p>}
      </div>
      <button
        type="button"
        onClick={onRun}
        disabled={disabled}
        aria-describedby={reasonId}
        className={`h-10 w-full rounded-full bg-[var(--lab-run)] text-[13px] font-medium text-white transition-[filter] duration-150 motion-reduce:transition-none hover:brightness-110 active:brightness-95 disabled:cursor-not-allowed disabled:bg-surface-2 disabled:text-text-muted disabled:ring-1 disabled:ring-inset disabled:ring-border disabled:hover:brightness-100 ${FOCUS}`}
      >
        {running ? 'Running…' : starting ? 'Starting…' : 'Run evaluation'}
      </button>

      {view && (
        <div className="mt-4" data-testid="job-progress">
          <div className="flex items-baseline justify-between gap-2 text-xs">
            <span aria-live="polite" className={view.tone === 'problem' ? 'text-warning' : 'text-text'}>{view.label}</span>
            {running && (
              <button type="button" onClick={onCancel} className={`h-6 min-w-6 rounded-full px-2 text-text-muted hover:text-text active:text-text ${FOCUS}`}>Cancel</button>
            )}
          </div>
          <div
            role="progressbar" aria-label="Evaluation progress" aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={view.fraction === null ? undefined : Math.round(view.fraction * 100)}
            aria-valuetext={view.detail || view.label}
            className="mt-2 h-2 overflow-hidden rounded-full bg-surface-2"
          >
            <div className="h-full rounded-full bg-accent transition-[width] duration-200 motion-reduce:transition-none" style={{ width: `${(view.fraction ?? 0) * 100}%` }} />
          </div>
          {view.detail && <p className="mt-2 text-xs tabular-nums text-text-muted">{view.detail}</p>}
        </div>
      )}
      </div>
    </div>
  )
}
