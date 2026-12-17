import { Suspense, lazy, useEffect } from 'react'
import { useRun } from './api/hooks'
import HomePage from './pages/HomePage'
import Skeleton from './components/Skeleton'
import CommandPalette from './workspace/CommandPalette'
import KeyboardShortcuts from './workspace/KeyboardShortcuts'
import PerfHud from './components/PerfHud'
import ShortcutsOverlay from './components/ShortcutsOverlay'
import { OnboardingDialog } from './components/OnboardingGuide'
import SettingsPanel from './components/SettingsPanel'
import DemoBadge from './components/DemoBadge'
import LiveRegion from './components/LiveRegion'
import { useUiStore } from './state/uiStore'
import { MANUAL_ALL_SESSIONS_RUN_ID, isManualRunId } from './api/types'
import { usePerfStore } from './state/perfStore'
import { dataVersionTag, dataVersionTitle } from './analytics/dataVersion'
import { applyThemeToDocument, useThemeBase, useThemeStore } from './state/themeStore'
import { isShortcut, isTypingTarget } from './keyboard/shortcuts'

// A manual session's analytics is a page of its own (FXR_V2_SPEC.md section 6); the
// dock workspace is for automated propbt runs. Loaded on first use with its charts.
const AnalyticsPage = lazy(() => import('./pages/AnalyticsPage'))
// Loaded on demand (G11c), so the landing page does not ship the replay workspace's chart engine,
// the dock workspace, the run list or the compare page up front.
const ComparePage = lazy(() => import('./pages/ComparePage'))
const RunsListPage = lazy(() => import('./pages/RunsListPage'))
const PassLabPanel = lazy(() => import('./panels/PassLabPanel'))
const Workspace = lazy(() => import('./workspace/Workspace'))
// The Eval Lab (#39): three full-bleed pages inside their own frame, loaded on first use.
const EvalLabPage = lazy(() => import('./lab/EvalLabPage'))
const StrategiesPage = lazy(() => import('./lab/StrategiesPage'))
const ImportPage = lazy(() => import('./lab/ImportPage'))
const SessionWorkspace = lazy(() => import('./workspace/SessionWorkspace'))

function PageFallback({ full = false }: { full?: boolean }) {
  return <Skeleton className={full ? 'm-6 h-[calc(100vh-48px)]' : 'm-6 h-24'} />
}

export default function App() {
  const selectedRunId = useUiStore((s) => s.selectedRunId)
  const selectRun = useUiStore((s) => s.selectRun)
  const selectedSessionId = useUiStore((s) => s.selectedSessionId)
  const selectSession = useUiStore((s) => s.selectSession)
  const landingTab = useUiStore((s) => s.landingTab)
  const setLandingTab = useUiStore((s) => s.setLandingTab)
  const compareRunIds = useUiStore((s) => s.compareRunIds)
  const setLandingTabFromRun = useUiStore((s) => s.setLandingTab)
  const distractionFree = useUiStore((s) => s.distractionFree)
  const labPage = useUiStore((s) => s.labPage)
  const setLabPage = useUiStore((s) => s.setLabPage)
  const { data: run } = useRun(selectedRunId)
  // A single manual session's analytics: where its back button goes.
  const backToSessionId =
    run?.source === 'manual' && run.session_ids?.length === 1 && selectedRunId !== MANUAL_ALL_SESSIONS_RUN_ID
      ? run.session_ids[0]
      : null
  const perfEnabled = usePerfStore((s) => s.enabled)
  const togglePerf = usePerfStore((s) => s.toggle)

  // Applies the persisted (or just-changed) theme to :root -- see
  // themeStore.ts's comment for why this is a CSS-custom-property push
  // rather than a Tailwind class swap (POLISH_ROADMAP Phase P6).
  const themeColors = useThemeStore((s) => s.colors)
  const themeMode = useThemeStore((s) => s.mode)
  const themeBase = useThemeBase()
  useEffect(() => {
    applyThemeToDocument(themeColors, themeMode, themeBase)
  }, [themeColors, themeMode, themeBase])

  // Lifted into uiStore so the session workspace's own top bar can open them.
  const shortcutsOpen = useUiStore((s) => s.shortcutsOpen)
  const setShortcutsOpen = useUiStore((s) => s.setShortcutsOpen)
  const settingsOpen = useUiStore((s) => s.settingsOpen)
  const setSettingsOpen = useUiStore((s) => s.setSettingsOpen)

  // The "?" shortcuts overlay is reachable from anywhere, same as the
  // command palette's own global Ctrl/Cmd-K listener (CommandPalette.tsx) --
  // both live at this top level rather than inside any one panel.
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target)) return

      if (isShortcut(e, 'showShortcuts')) {
        e.preventDefault()
        setShortcutsOpen(!useUiStore.getState().shortcutsOpen)
      } else if (isShortcut(e, 'closeOverlay')) {
        setShortcutsOpen(false)
        setSettingsOpen(false)
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [setShortcutsOpen, setSettingsOpen])

  return (
    <div className="min-h-screen bg-bg text-text">
      {/* REPLICA_ROADMAP.md Batch 5: distraction-free chart mode hides this
          whole header (Workspace.tsx switches its own height calc to match,
          and drops its "Layout:" preset row the same way) -- ChartPanel.tsx
          owns the actual toggle/shortcut/button, this just reacts to it. */}
      {/* A session is a full-bleed workspace with its own top bar (SessionTopBar),
          so the global header only shows on the other screens. */}
      {labPage && (
        <div key={labPage} className="propbt-fade-in">
          <Suspense fallback={<PageFallback full />}>
            {labPage === 'eval' ? <EvalLabPage /> : labPage === 'strategies' ? <StrategiesPage /> : <ImportPage />}
          </Suspense>
        </div>
      )}
      {!labPage && !distractionFree && !(selectedSessionId && !compareRunIds) && (
        <header className="flex h-[52px] items-center gap-3 border-b border-border px-6">
          <h1 className="text-sm font-semibold tracking-wide text-text">propbt viz</h1>
          {!compareRunIds && selectedRunId && (
            <>
              <div className="h-4 w-px bg-surface-2" />
              <button
                onClick={() => {
                  // One session's analytics goes back to that session's
                  // workspace; the pooled all-sessions scope to the Sessions
                  // list; an automated run to Runs.
                  if (backToSessionId) {
                    selectSession(backToSessionId)
                    return
                  }
                  if (isManualRunId(selectedRunId)) setLandingTabFromRun('sessions')
                  selectRun(null)
                }}
                className="h-7 rounded bg-surface-2 px-2 text-xs text-text hover:bg-surface-2-hover"
              >
                &larr; {backToSessionId ? 'Session' : isManualRunId(selectedRunId) ? 'Sessions' : 'Runs'}
              </button>
              {isManualRunId(selectedRunId) ? (
                <>
                  <span className="text-xs text-text">{run?.config_name ?? 'Manual analytics'}</span>
                  <span className="text-xs text-text-muted">analytics</span>
                </>
              ) : (
                <span className="font-mono text-xs text-text-muted">{selectedRunId}</span>
              )}
              {run && <span className="text-xs text-text-muted">{(run.instruments?.length ? run.instruments.join(' + ') : run.instrument)}</span>}
              {run && (
                <span
                  className="text-xs text-text-muted"
                  title={dataVersionTitle(run.data_versions ?? run.data_version)}
                >
                  {dataVersionTag(run.data_versions ?? run.data_version)}
                </span>
              )}
            </>
          )}
          <span className="ml-auto">
            <DemoBadge />
          </span>
          <button
            onClick={togglePerf}
            title="Toggle the perf HUD (render/fetch timings)"
            className={`h-7 rounded px-2 text-xs transition-colors ${
              perfEnabled ? 'bg-accent text-on-accent' : 'bg-surface-2 text-text-muted hover:bg-surface-2-hover'
            }`}
          >
            Perf
          </button>
          <button
            onClick={() => setSettingsOpen(true)}
            title="Settings: themes, layouts, shortcuts, data defaults"
            className="h-7 rounded bg-surface-2 px-2 text-xs text-text transition-colors hover:bg-surface-2-hover"
          >
            Settings
          </button>
          <span className="text-xs text-text-muted">
            {/* Keycap padding matches ShortcutsList (px-1 py-1). */}
            <kbd className="rounded border border-border px-1 py-1">Ctrl/Cmd K</kbd> commands &middot;{' '}
            <button onClick={() => setShortcutsOpen(true)} className="inline-flex h-7 w-7 items-center justify-center rounded border border-border hover:border-border-hover hover:text-text">
              ?
            </button>{' '}
            shortcuts
          </span>
        </header>
      )}
      {!labPage && compareRunIds && (
        <div key="compare" className="propbt-fade-in">
          <Suspense fallback={<PageFallback />}>
            <ComparePage />
          </Suspense>
        </div>
      )}
      {!labPage && !compareRunIds && !selectedRunId && !selectedSessionId && (
        <div key="landing">
          {/* FXR_SPEC.md phase F1: a tab switcher between completed
              automated-backtest runs and manual-replay sessions -- the two
              are unrelated data models (see uiStore.ts's own comment), so
              this just decides which list page is mounted. */}
          <div className="flex gap-2 border-b border-border px-6 pt-4">
            <button
              onClick={() => setLandingTab('sessions')}
              className={`rounded-t px-3 py-2 text-xs ${
                landingTab === 'sessions' ? 'bg-surface text-text' : 'text-text-muted hover:text-text'
              }`}
            >
              Home
            </button>
            <button
              onClick={() => setLandingTab('runs')}
              className={`rounded-t px-3 py-2 text-xs ${
                landingTab === 'runs' ? 'bg-surface text-text' : 'text-text-muted hover:text-text'
              }`}
            >
              Runs
            </button>
            <button
              onClick={() => setLandingTab('passlab')}
              className={`rounded-t px-3 py-2 text-xs ${
                landingTab === 'passlab' ? 'bg-surface text-text' : 'text-text-muted hover:text-text'
              }`}
            >
              Pass Lab
            </button>
            <button
              onClick={() => setLabPage('eval')}
              className="rounded-t px-3 py-2 text-xs text-text-muted hover:text-text"
            >
              Eval Lab
            </button>
          </div>
          {landingTab === 'passlab' ? (
            // Header 52px + this tab row 49px. A fixed height, so the panel's own scroll keeps its banner in view.
            <div className="h-[calc(100vh-101px)]">
              <Suspense fallback={<PageFallback />}>
                <PassLabPanel />
              </Suspense>
            </div>
          ) : landingTab === 'runs' ? (
            <Suspense fallback={<PageFallback />}>
              <RunsListPage />
            </Suspense>
          ) : (
            <HomePage />
          )}
        </div>
      )}
      {!labPage && !compareRunIds && selectedRunId && (
        // No key on selectedRunId here: Workspace must stay mounted across
        // a run switch (see its own comment -- the run-change reset effect
        // relies on exactly that), so this only fades in on the
        // runs-list -> workspace mount transition, not on every run switch.
        <div className="propbt-fade-in">
          {isManualRunId(selectedRunId) ? (
            <Suspense fallback={<Skeleton className="m-6 h-24" />}>
              <AnalyticsPage />
            </Suspense>
          ) : (
            <Suspense fallback={<PageFallback full />}>
              <Workspace />
            </Suspense>
          )}
        </div>
      )}
      {!labPage && !compareRunIds && selectedSessionId && (
        <div key={selectedSessionId} className="propbt-fade-in h-screen">
          <Suspense fallback={<PageFallback full />}>
            <SessionWorkspace sessionId={selectedSessionId} />
          </Suspense>
        </div>
      )}
      <CommandPalette />
      <KeyboardShortcuts />
      <PerfHud />
      <LiveRegion />
      <OnboardingDialog />
      <ShortcutsOverlay open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <SettingsPanel open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  )
}
