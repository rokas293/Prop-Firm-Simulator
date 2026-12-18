// The Eval Lab's frame: a dark icon rail, a thin status strip and an optional docked ticket panel around a soft canvas
// (DESIGN_LANGUAGE.md section 11). Only the three lab pages use it; the rest of the app keeps its own header.
import type { ReactNode } from 'react'
import { ArrowLeft, FileUp, FlaskConical, ListChecks, Moon, Sun } from 'lucide-react'
import DemoBadge from '../components/DemoBadge'
import { useThemeStore } from '../state/themeStore'
import { useUiStore, type LabPage } from '../state/uiStore'
import { FOCUS } from './ui'

const PAGES: { id: LabPage; label: string; icon: typeof FlaskConical }[] = [
  { id: 'eval', label: 'Eval Lab', icon: FlaskConical },
  { id: 'strategies', label: 'Strategies', icon: ListChecks },
  { id: 'import', label: 'Import', icon: FileUp },
]

function RailButton({ label, active, onClick, children }: { label: string; active?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      aria-current={active ? 'page' : undefined}
      className={`relative flex h-10 w-10 items-center justify-center rounded-full transition-colors duration-150 motion-reduce:transition-none ${FOCUS} ${
        active ? 'bg-accent/15 text-accent-fg hover:bg-accent/25 active:bg-accent/30' : 'text-text-muted hover:bg-surface-2 hover:text-text active:bg-border'
      }`}
    >
      {children}
    </button>
  )
}

export default function LabShell({ page, title, status, ticket, ticketLabel = 'Evaluation ticket', children }: {
  page: LabPage
  title: string
  status?: ReactNode
  ticket?: ReactNode
  ticketLabel?: string
  children: ReactNode
}) {
  const setLabPage = useUiStore((s) => s.setLabPage)
  const mode = useThemeStore((s) => s.mode)
  const setMode = useThemeStore((s) => s.setMode)

  return (
    <div className="lab-shell flex h-screen bg-[var(--lab-frame)]">
      <nav aria-label="Eval Lab" className="lab-frame flex w-16 shrink-0 flex-col items-center gap-2 py-4">
        {PAGES.map(({ id, label, icon: Icon }) => (
          <RailButton key={id} label={label} active={page === id} onClick={() => setLabPage(id)}>
            <Icon size={16} strokeWidth={1.75} />
          </RailButton>
        ))}
        <div className="flex-1" />
        <RailButton label={mode === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme'} onClick={() => setMode(mode === 'dark' ? 'light' : 'dark')}>
          {mode === 'dark' ? <Sun size={16} strokeWidth={1.75} /> : <Moon size={16} strokeWidth={1.75} />}
        </RailButton>
        <RailButton label="Back to the app" onClick={() => setLabPage(null)}>
          <ArrowLeft size={16} strokeWidth={1.75} />
        </RailButton>
      </nav>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="lab-frame flex h-12 shrink-0 items-center gap-4 px-4 text-text">
          <h1 className="text-[13px] font-medium text-text">{title}</h1>
          <div className="flex min-w-0 flex-1 items-center gap-3">{status}</div>
          <DemoBadge />
        </header>
        <div className="flex min-h-0 flex-1">
          <main className="lab-canvas min-w-0 flex-1 overflow-y-auto rounded-tl-[20px]">{children}</main>
          {ticket && (
            <aside aria-label={ticketLabel} className="lab-frame w-[320px] shrink-0 overflow-y-auto bg-surface px-4 pt-4 text-text">
              {ticket}
            </aside>
          )}
        </div>
      </div>
    </div>
  )
}
