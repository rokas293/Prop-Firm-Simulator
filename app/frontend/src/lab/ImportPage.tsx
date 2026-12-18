// Drop a TradingView export and read how it compares with our bars. The ticket holds the file and its settings, the
// canvas the report and the stored imports. Every number is the API's; a refusal is shown in words with its numbers.
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle, FileUp, Info } from 'lucide-react'
import { LabApiError } from '../api/client'
import { useDeleteEvalLabImport, useEvalLabImports, useImportEvalLabList } from '../api/hooks'
import type { EvalLabFillMode, EvalLabImport, EvalLabReconciliation } from '../api/types'
import EmptyState from '../components/EmptyState'
import Skeleton from '../components/Skeleton'
import { fmtRate } from '../passlab/views'
import { useUiStore } from '../state/uiStore'
import { FILL_WORDS, fmtPoints, refusalWords } from './importWords'
import LabShell from './LabShell'
import { FOCUS, MICRO, Pill, Section, Segmented, StatCard } from './ui'

const FILL_HELP: Record<EvalLabFillMode, string> = {
  auto: 'Reads the prices in the file and picks one of the other two.',
  bar: 'For entries and exits at a bar’s open or close.',
  level: 'For stop entries, stops and targets filled inside a bar.',
}
const INPUT = `h-8 w-full rounded-full bg-surface-2 px-3 text-xs tabular-nums text-text hover:bg-surface-2-hover ${FOCUS}`
const SOFT = `h-7 shrink-0 whitespace-nowrap rounded-full px-3 text-xs text-text ring-1 ring-inset ring-border transition-colors duration-150 motion-reduce:transition-none hover:bg-surface-2-hover active:bg-border disabled:cursor-not-allowed disabled:opacity-40 ${FOCUS}`
const ROW_ACTION = `h-6 shrink-0 whitespace-nowrap rounded-full px-2 text-xs text-text-muted transition-colors duration-150 motion-reduce:transition-none hover:bg-surface-2-hover hover:text-text active:bg-border ${FOCUS}`
const HEAD = `py-2 pr-4 align-bottom last:pr-0 ${MICRO}`
const CELL = 'py-2 pr-4 align-top last:pr-0'
const NUMBER = `${CELL} text-right tabular-nums`

const day = (utc: string) => utc.slice(0, 10)
const settingsLine = (i: EvalLabImport) =>
  `${i.symbol} · ${i.bar_minutes}-minute bars · ${i.chart_timezone} · ${FILL_WORDS[i.fill_mode]} · data v${i.data_version}`

function timezones(): { zone: string; label: string }[] {
  const zones = [{ zone: 'America/New_York', label: 'New York' }, { zone: 'America/Chicago', label: 'Chicago' }, { zone: 'UTC', label: 'UTC' }]
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone
  return local && !zones.some((z) => z.zone === local) ? [...zones, { zone: local, label: 'Local' }] : zones
}

function Field({ label, help, children }: { label: string; help: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label}>
      <span className={MICRO}>{label}</span>
      <div className="mt-2 flex flex-col gap-2">{children}</div>
      <p className="mt-1 text-xs leading-[1.4] text-text-muted">{help}</p>
    </div>
  )
}

function DropZone({ file, onFile }: { file: File | null; onFile: (file: File) => void }) {
  const [over, setOver] = useState(false)
  // A file dropped anywhere on the page is taken, so a near miss never makes the browser open it.
  useEffect(() => {
    const dragOver = (e: DragEvent) => { e.preventDefault(); setOver(true) }
    const leave = (e: DragEvent) => { if (!e.relatedTarget) setOver(false) }
    const drop = (e: DragEvent) => {
      e.preventDefault()
      setOver(false)
      const dropped = e.dataTransfer?.files?.[0]
      if (dropped) onFile(dropped)
    }
    window.addEventListener('dragover', dragOver)
    window.addEventListener('dragleave', leave)
    window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragover', dragOver)
      window.removeEventListener('dragleave', leave)
      window.removeEventListener('drop', drop)
    }
  }, [onFile])
  return (
    <label
      className={`flex cursor-pointer flex-col items-center gap-1 rounded-xl border border-dashed px-3 py-5 text-center transition-colors duration-150 motion-reduce:transition-none hover:border-border-hover hover:bg-surface-2/60 focus-within:outline focus-within:outline-2 focus-within:outline-accent-fg ${over ? 'border-accent bg-accent/15' : 'border-border'}`}
    >
      <FileUp size={16} strokeWidth={1.75} className="text-text-muted" aria-hidden="true" />
      <span className="max-w-full truncate text-xs font-medium text-text">{file ? file.name : 'Drop a TradingView export here'}</span>
      <span className="text-xs text-text-muted">{file ? 'Drop or choose another to replace it' : 'or choose a file: XLSX or CSV'}</span>
      <input
        type="file" accept=".xlsx,.csv" className="sr-only" aria-label="TradingView export file"
        onChange={(e) => { const chosen = e.target.files?.[0]; if (chosen) onFile(chosen); e.target.value = '' }}
      />
    </label>
  )
}

/** The stored import's numbers, or the ones a refused file came with. */
function ReportBody({ report, fillMode, limit, minShare, refused = false }: {
  refused?: boolean
  report: EvalLabReconciliation
  fillMode: 'bar' | 'level'
  limit: number | undefined
  minShare: number | undefined
}) {
  const rows = report.totals_rows
  const difference = rows[0]?.difference_points ?? 0
  const evidence = report.mode_evidence?.entries_at_bar_open
  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-3 gap-4">
        <StatCard
          label="Matched" value={fmtRate(report.matched_share)}
          note={`${(report.matched_trades ?? 0).toLocaleString('en-US')} of ${report.trades.toLocaleString('en-US')} trades placed on our bars`}
        />
        <StatCard
          label={limit === undefined ? 'Close to TradingView' : `Within ${limit} points`} value={fmtRate(report.share_within)}
          note={`${minShare === undefined ? 'Share of trades' : `Needs at least ${Math.round(minShare * 100)}%`}${fillMode === 'level' ? ', roll weeks left out' : ''}`}
        />
        <StatCard label="Difference" value={`${fmtPoints(difference, true)} pts`} note="Our total minus TradingView’s, all trades" />
      </div>

      <Section title="Totals" note="In index points, one contract per trade.">
        <table className="w-full text-xs text-text">
          <caption className="sr-only">Our totals next to TradingView’s</caption>
          <thead>
            <tr className="border-b border-border text-left">
              <th scope="col" className={HEAD}>Trades counted</th>
              <th scope="col" className={`${HEAD} text-right`}>Count</th>
              <th scope="col" className={`${HEAD} text-right`}>Ours</th>
              <th scope="col" className={`${HEAD} text-right`}>TradingView</th>
              <th scope="col" className={`${HEAD} text-right`}>Difference</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}>
                <td className={CELL}>{r.label}</td>
                <td className={NUMBER}>{r.trades.toLocaleString('en-US')}</td>
                <td className={NUMBER}>{fmtPoints(r.our_points)}</td>
                <td className={NUMBER}>{fmtPoints(r.tradingview_points)}</td>
                <td className={NUMBER}>{fmtPoints(r.difference_points, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="mt-3 flex flex-col gap-1 text-xs leading-[1.4] text-text-muted">
          {fillMode === 'level' && difference > 0 && (
            <p className="flex items-start gap-2 rounded bg-warning/15 px-3 py-2 text-text" data-testid="optimism-note">
              <Info size={16} strokeWidth={1.75} className="shrink-0 text-[var(--color-warning-fg)]" aria-hidden="true" />
              Our total is {fmtPoints(difference)} points higher than TradingView’s. Our replay can fill time exits a little better than TradingView did, so read a thin edge with caution.
            </p>
          )}
          {fillMode === 'bar' && <p>In this mode the prices are our own bars’. TradingView’s come from its own contract series, so the totals can differ.</p>}
          {report.fill_mode_requested === 'auto' && evidence !== null && evidence !== undefined && (
            <p>Fill mode chosen automatically: {FILL_WORDS[fillMode].toLowerCase()}. {Math.round(evidence * 100)}% of entries sat at our bar’s open.</p>
          )}
          {report.reversals_closed_early > 0 && (
            <p>Exits moved one minute earlier because the next trade opened on the same chart bar: {report.reversals_closed_early}.</p>
          )}
        </div>
      </Section>

      {report.unmatched.length === 0 ? (
        <p className="text-xs text-text-muted">No unmatched trades: every trade was placed on our bars.</p>
      ) : (
        <Section title={`Unmatched trades (${report.unmatched.length})`} note={refused ? undefined : report.unmatched_note}>
          <ul className="flex flex-col gap-1 text-xs text-text">
            {Object.entries(report.unmatched_by_reason).map(([reason, count]) => (
              <li key={reason}><span className="tabular-nums">{count} ×</span> {reason}</li>
            ))}
          </ul>
          <div className="mt-3 max-h-64 overflow-y-auto" tabIndex={0} role="region" aria-label="Unmatched trade list">
            <table className="w-full text-xs text-text">
              <thead className="sticky top-0 bg-[var(--lab-card)]">
                <tr className="border-b border-border text-left">
                  <th scope="col" className={HEAD}>Trade</th>
                  <th scope="col" className={HEAD}>Day</th>
                  <th scope="col" className={HEAD}>Why</th>
                  <th scope="col" className={`${HEAD} text-right`}>TradingView points</th>
                </tr>
              </thead>
              <tbody>
                {report.unmatched.map((u) => (
                  <tr key={u.trade_no}>
                    <td className={`${CELL} tabular-nums`}>{u.trade_no}</td>
                    <td className={`${CELL} whitespace-nowrap tabular-nums`}>{u.day}</td>
                    <td className={CELL}>{u.reason}{u.roll_week ? ' (roll week)' : ''}</td>
                    <td className={NUMBER}>{fmtPoints(u.points, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}
    </div>
  )
}

function ImportReport({ shown, onOpen, onDelete }: { shown: EvalLabImport; onOpen: () => void; onDelete: () => void }) {
  return (
    <section aria-label="Import report" className="flex flex-col gap-4">
      {shown.reused && (
        <p role="status" className="lab-card flex items-start gap-2 px-4 py-3 text-xs leading-[1.4] text-text">
          <Info size={16} strokeWidth={1.75} className="shrink-0 text-text-muted" aria-hidden="true" />
          <span>
            This file was already imported on {day(shown.created_utc)}, so the stored import is shown and nothing new was saved.
            {shown.differs.length > 0 && ` It was imported with a different ${shown.differs.join(', ')}. To use your new settings, delete it and import the file again.`}
          </span>
        </p>
      )}
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="truncate text-base font-medium text-text">{shown.label}</h2>
          <p className="mt-1 text-xs tabular-nums text-text-muted">{settingsLine(shown)}</p>
        </div>
        <div className="flex gap-2">
          <button type="button" className={SOFT} onClick={onDelete}>Delete import</button>
          <button type="button" className={SOFT} onClick={onOpen}>
            Open in Eval Lab
          </button>
        </div>
      </div>
      <ReportBody report={shown.reconciliation} fillMode={shown.fill_mode} limit={shown.tolerance.max_trade_points} minShare={shown.tolerance.min_share_within} />
    </section>
  )
}

function Refusal({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error)
  const words = refusalWords(message)
  const report = error instanceof LabApiError ? (error.report as EvalLabReconciliation | undefined) : undefined
  return (
    <section aria-label="Import refused" className="flex flex-col gap-4">
      <div role="alert" className="lab-card flex items-start gap-3 p-4">
        <AlertTriangle size={16} strokeWidth={1.75} className="shrink-0 text-[var(--color-warning-fg)]" aria-hidden="true" />
        <div className="max-w-[80ch]">
          <h2 className="text-base font-medium text-text">{words.title}</h2>
          <p className="mt-2 text-[13px] leading-[1.5] text-text">{words.detail}</p>
          {words.next && <p className="mt-1 text-xs leading-[1.5] text-text-muted">{words.next}</p>}
          <p className="mt-2 text-xs text-text-muted">Nothing was saved.</p>
        </div>
      </div>
      {report?.totals_rows && (
        <ReportBody report={report} fillMode={report.fill_mode_used === 'level' ? 'level' : 'bar'} limit={undefined} minShare={undefined} refused />
      )}
    </section>
  )
}

function DeleteDialog({ target, busy, error, onConfirm, onCancel }: {
  target: EvalLabImport
  busy: boolean
  error: string | null
  onConfirm: () => void
  onCancel: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const titleId = useId()
  const textId = useId()
  // Focus starts on Cancel and goes back where it was.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    cancel.current?.focus()
    return () => before?.focus?.()
  }, [])
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape' && !busy) onCancel()
    if (e.key !== 'Tab') return
    const buttons = [...(box.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
    if (!buttons.length) return
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement)
    e.preventDefault()
    buttons[(at + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length].focus()
  }
  return (
    <div className="propbt-cmdk-overlay" onClick={busy ? undefined : onCancel}>
      <div
        ref={box} role="alertdialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={textId}
        className="propbt-settings-content w-[min(440px,92vw)]! p-4" onClick={(e) => e.stopPropagation()} onKeyDown={keys}
      >
        <h2 id={titleId} className="text-base font-medium text-text">Delete this import?</h2>
        <div id={textId} className="mt-2 flex flex-col gap-2 text-xs leading-[1.5] text-text-muted">
          <p className="break-words text-text">{target.label} · {target.symbol}</p>
          <p>
            This removes the imported trades and {target.n_results === 0 ? 'anything worked out from them' : `its ${target.n_results} saved ${target.n_results === 1 ? 'result' : 'results'}`}. It cannot be undone.
          </p>
          <p>The count of configs already tried on it is kept: importing this file again with the same settings continues that count.</p>
        </div>
        {error && <p role="alert" className="mt-3 text-xs text-negative-fg">{error}</p>}
        <div className="mt-4 flex justify-end gap-2">
          <button ref={cancel} type="button" className={SOFT} onClick={onCancel} disabled={busy}>Cancel</button>
          <button
            type="button" onClick={onConfirm} disabled={busy}
            className={`${SOFT} font-medium`}
          >
            {busy ? 'Deleting…' : 'Delete import'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function ImportPage() {
  const imports = useEvalLabImports()
  const upload = useImportEvalLabList()
  const remove = useDeleteEvalLabImport()
  const openInEvalLab = useUiStore((s) => s.openInEvalLab)
  const [zones] = useState(timezones)
  const [file, setFile] = useState<File | null>(null)
  const [timezone, setTimezone] = useState('America/New_York')
  const [symbol, setSymbol] = useState('MNQ')
  const [dataVersion, setDataVersion] = useState(2)
  const [barMinutes, setBarMinutes] = useState(5)
  const [fillMode, setFillMode] = useState<EvalLabFillMode>('auto')
  const [selected, setSelected] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<EvalLabImport | null>(null)
  const reasonId = useId()

  const list = imports.data ?? []
  // The answer to the upload carries "already imported"; the list's copy of the same import does not.
  const shown = upload.data && upload.data.id === selected ? upload.data : list.find((i) => i.id === selected) ?? null
  const problem = !file ? 'Choose a file first.'
    : !timezone.trim() ? 'Enter the chart’s timezone.'
      : !(Number.isInteger(barMinutes) && barMinutes >= 1 && barMinutes <= 240) ? 'Bar length must be 1 to 240 minutes.'
        : null

  const open = (i: EvalLabImport) => openInEvalLab({ strategy: i.strategy, symbol: i.symbol, dataVersion: i.data_version })
  const view = (id: string) => { upload.reset(); setSelected(id) }
  const askDelete = (i: EvalLabImport) => { remove.reset(); setDeleting(i) }

  const submit = () => {
    if (!file || problem) return
    setSelected(null)
    upload.mutate(
      { file, params: { filename: file.name, timezone: timezone.trim(), symbol, data_version: dataVersion, bar_minutes: barMinutes, fill_mode: fillMode } },
      { onSuccess: (made) => setSelected(made.id) },
    )
  }

  const confirmDelete = () => {
    if (!deleting) return
    const id = deleting.id
    remove.mutate(id, {
      onSuccess: () => {
        setDeleting(null)
        if (selected === id) setSelected(null)
        if (upload.data?.id === id) upload.reset()
      },
    })
  }

  const ticket = (
    <div data-testid="import-ticket" className="flex flex-col gap-4">
      <h2 className="text-[13px] font-medium text-text">Import a trade list</h2>
      <DropZone file={file} onFile={setFile} />
      <Field label="Chart timezone" help="The timezone your TradingView chart showed when you exported. The file does not say.">
        <input type="text" aria-label="Chart timezone name" value={timezone} onChange={(e) => setTimezone(e.target.value)} className={INPUT} spellCheck={false} />
        <div className="flex flex-wrap gap-2">
          {zones.map((z) => (
            <Pill key={z.zone} selected={timezone === z.zone} onClick={() => setTimezone(z.zone)} title={z.zone}>{z.label}</Pill>
          ))}
        </div>
      </Field>
      <Field label="Symbol" help="The futures contract the strategy traded.">
        <div><Segmented label="Symbol choice" value={symbol} options={[{ value: 'MNQ', label: 'MNQ' }, { value: 'MES', label: 'MES' }]} onChange={setSymbol} /></div>
      </Field>
      <Field label="Data version" help="Which of our bar sets the trades are checked against. v2 is the current one.">
        <div><Segmented label="Data version choice" value={dataVersion} options={[{ value: 2, label: 'v2' }, { value: 1, label: 'v1' }]} onChange={setDataVersion} /></div>
      </Field>
      <Field label="Bar length (minutes)" help="The timeframe of the chart the strategy ran on.">
        <div className="flex items-center gap-2">
          {[1, 5, 15].map((m) => <Pill key={m} selected={barMinutes === m} onClick={() => setBarMinutes(m)}>{m}</Pill>)}
          <input
            type="number" min={1} max={240} step={1} aria-label="Bar length in minutes" value={Number.isNaN(barMinutes) ? '' : barMinutes}
            onChange={(e) => setBarMinutes(e.target.valueAsNumber)} className={`${INPUT} w-20!`}
          />
        </div>
      </Field>
      <Field label="Fills" help={FILL_HELP[fillMode]}>
        <div>
          <Segmented
            label="Fill mode" value={fillMode} onChange={setFillMode}
            options={(['auto', 'bar', 'level'] as const).map((value) => ({ value, label: FILL_WORDS[value] }))}
          />
        </div>
      </Field>
      <div className="sticky bottom-0 -mx-4 border-t border-border bg-surface px-4 pb-4 pt-3">
        {problem && <p id={reasonId} className="mb-2 text-xs text-text-muted">{problem}</p>}
        <button
          type="button" onClick={submit} disabled={problem !== null || upload.isPending} aria-describedby={problem ? reasonId : undefined}
          className={`h-10 w-full rounded-full bg-[var(--lab-run)] text-[13px] font-medium text-white transition-[filter] duration-150 motion-reduce:transition-none hover:brightness-110 active:brightness-95 disabled:cursor-not-allowed disabled:bg-surface-2 disabled:text-text-muted disabled:ring-1 disabled:ring-inset disabled:ring-border disabled:hover:brightness-100 ${FOCUS}`}
        >
          {upload.isPending ? 'Importing…' : 'Import'}
        </button>
      </div>
    </div>
  )

  return (
    <LabShell
      page="import" title="Import" ticket={ticket} ticketLabel="Import settings"
      status={imports.data && <span className="text-xs tabular-nums text-text-muted">{list.length} stored {list.length === 1 ? 'import' : 'imports'} · in-sample only</span>}
    >
      <div className="flex flex-col gap-4 p-6">
        {upload.isPending ? (
          <div role="status" aria-label="Importing the file" className="flex flex-col gap-4">
            <Skeleton className="h-6 w-72" />
            <div className="grid grid-cols-3 gap-4"><Skeleton className="h-24" /><Skeleton className="h-24" /><Skeleton className="h-24" /></div>
            <Skeleton className="h-40 w-full" />
          </div>
        ) : upload.isError ? (
          <Refusal error={upload.error} />
        ) : shown ? (
          <ImportReport shown={shown} onOpen={() => open(shown)} onDelete={() => askDelete(shown)} />
        ) : (
          <div className="lab-card p-4 text-xs leading-[1.5] text-text-muted">
            <h2 className="text-[13px] font-medium text-text">What an import reports</h2>
            <p className="mt-1 max-w-[80ch]">
              Each trade in the file is placed on our own bars. The report shows how many could be placed, which could not
              and why, and our total next to TradingView’s. A list that does not match is refused and nothing is saved.
              Only in-sample dates are accepted.
            </p>
          </div>
        )}

        <Section title="Imports">
          {imports.isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : imports.isError ? (
            <p role="alert" className="text-xs text-text">The imports could not be listed: {(imports.error as Error).message}</p>
          ) : list.length === 0 ? (
            <EmptyState title="Nothing imported yet" hint="Drop a TradingView export in the panel on the right." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-text">
                <caption className="sr-only">Stored imports, newest first</caption>
                <thead>
                  <tr className="border-b border-border text-left">
                    <th scope="col" className={HEAD}>Import</th>
                    <th scope="col" className={HEAD}>Market</th>
                    <th scope="col" className={HEAD}>Fills</th>
                    <th scope="col" className={`${HEAD} text-right`}>Matched</th>
                    <th scope="col" className={`${HEAD} text-right`}>Results</th>
                    <th scope="col" className={HEAD}><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((i) => (
                    <tr key={i.id} aria-current={i.id === selected ? 'true' : undefined} className={`border-b border-border last:border-0 ${i.id === selected ? 'bg-surface-2' : 'hover:bg-surface-2/60'}`}>
                      <td className={CELL}>
                        <div className="max-w-[28ch] break-words">{i.label}</div>
                        <div className="text-xs tabular-nums text-text-muted">{day(i.created_utc)}</div>
                      </td>
                      <td className={`${CELL} whitespace-nowrap`}>{i.symbol} · {i.bar_minutes}m</td>
                      <td className={CELL}>{FILL_WORDS[i.fill_mode]}</td>
                      <td className={NUMBER}>{fmtRate(i.reconciliation.matched_share)}</td>
                      <td className={NUMBER}>{i.n_results}</td>
                      <td className={CELL}>
                        <div className="flex justify-end gap-1">
                          <button type="button" className={ROW_ACTION} aria-label={`Show the report for ${i.label}`} onClick={() => view(i.id)}>Report</button>
                          <button type="button" className={ROW_ACTION} aria-label={`Open ${i.label} in Eval Lab`} onClick={() => open(i)}>Open in Eval Lab</button>
                          <button type="button" className={ROW_ACTION} aria-label={`Delete ${i.label}`} onClick={() => askDelete(i)}>Delete</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      </div>
      {deleting && (
        <DeleteDialog
          target={deleting} busy={remove.isPending} error={remove.isError ? (remove.error as Error).message : null}
          onConfirm={confirmDelete} onCancel={() => setDeleting(null)}
        />
      )}
    </LabShell>
  )
}
