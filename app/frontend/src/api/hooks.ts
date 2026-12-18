import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { fetchBarsInWorker } from '../workers/barsWorkerClient'
import type { StatsScope, TradeQueryParams } from '../state/tradeStore'
import type {
  AddScreenshotRequest,
  EvalLabSpec,
  EvalLabImportParams,
  AutopilotState,
  BacktestSessionDetail,
  CreateManualTradeRequest,
  CreateSessionRequest,
  IndicatorName,
  ManualTrade,
  PersistedPosition,
  PersistedWorkingOrder,
  CompareRequest,
  SetAutopilotRequest,
  UpdateSessionSettingsRequest,
  UpdateTradeJournalRequest,
} from './types'

export type { StatsScope }

export function useRuns() {
  return useQuery({ queryKey: ['runs'], queryFn: api.listRuns })
}

// ---- E2 Pass Lab ----

export function usePassLabStatus() {
  return useQuery({ queryKey: ['pass-lab', 'status'], queryFn: api.getPassLabStatus, retry: false })
}

export function usePassLabGrid(symbol: string) {
  return useQuery({ queryKey: ['pass-lab', 'grid', symbol], queryFn: () => api.getPassLabGrid(symbol) })
}

export function usePassLabTop10(symbol: string) {
  return useQuery({ queryKey: ['pass-lab', 'top10', symbol], queryFn: () => api.getPassLabTop10(symbol) })
}

export function usePassLabConfig(symbol: string, configId: string) {
  return useQuery({
    queryKey: ['pass-lab', 'config', symbol, configId],
    queryFn: () => api.getPassLabConfig(symbol, configId),
    // Holds the last render while the next config loads, with no skeleton flash or layout jump.
    placeholderData: keepPreviousData,
  })
}

export function useRequestPassLabSample() {
  return useMutation({
    mutationFn: ({ symbol, configId, outcome }: { symbol: string; configId: string; outcome: 'passed' | 'failed' }) =>
      api.requestPassLabSample(symbol, configId, outcome),
  })
}

// Prefetches a run's heaviest panel payloads on hover in the runs list
// (POLISH_ROADMAP Phase P4) so clicking through to the workspace mostly
// hits warm cache instead of every panel triggering its own fresh round
// trip. Doesn't chase every filtered/scoped variant a panel might request
// (e.g. Dashboard's IS-scoped trades depend on the run's own
// is_oos_split_date, unknown until /runs/{id} itself resolves) -- just the
// unfiltered trades list, the default ('oos') and 'all' stats scopes, and
// the run metadata, which cover the first paint of every panel that opens
// by default.
export function usePrefetchRun() {
  const queryClient = useQueryClient()
  return (runId: string) => {
    void queryClient.prefetchQuery({ queryKey: ['run', runId], queryFn: () => api.getRun(runId) })
    void queryClient.prefetchQuery({ queryKey: ['trades', runId, undefined], queryFn: () => api.getTrades(runId) })
    void queryClient.prefetchQuery({ queryKey: ['trades', runId, {}], queryFn: () => api.getTrades(runId, {}) })
    void queryClient.prefetchQuery({ queryKey: ['stats', runId, 'oos'], queryFn: () => api.getStats(runId, 'oos') })
    void queryClient.prefetchQuery({ queryKey: ['stats', runId, 'all'], queryFn: () => api.getStats(runId, 'all') })
  }
}

export function useRun(runId: string | null) {
  return useQuery({
    queryKey: ['run', runId],
    queryFn: () => api.getRun(runId as string),
    enabled: runId !== null,
  })
}

export function useTrades(runId: string | null, filters?: TradeQueryParams) {
  return useQuery({
    queryKey: ['trades', runId, filters],
    queryFn: () => api.getTrades(runId as string, filters),
    enabled: runId !== null,
  })
}

// Bar fetch + JSON parse happens in a Web Worker, not on the main thread
// (POLISH_ROADMAP Phase P4) -- see workers/barsWorkerClient.ts. react-query
// still owns caching/dedup/loading state exactly as before; only where the
// bytes get fetched and parsed changes.
//
// `keepPrevious` (G5, the replay feed): while a re-anchored window loads, keep handing
// back the last window's bars (same instrument only) instead of nothing, so the replay
// neither blanks nor loses its cursor mid-swap. A new array arriving is how callers
// notice the swap.
// `dataVersion` is first and required: the bars of a stored session or run are its own version's
// (null while that is still loading, so nothing is fetched on a guess).
export function useBars(
  dataVersion: number | null,
  instrument: string | null,
  tf: string,
  from: number | null,
  to: number | null,
  maxPoints = 2000,
  keepPrevious = false,
) {
  return useQuery({
    queryKey: ['bars', instrument, tf, from, to, maxPoints, dataVersion],
    queryFn: () =>
      fetchBarsInWorker({
        instrument: instrument as string, tf, from: from as number, to: to as number, max_points: maxPoints,
        data_version: dataVersion as number,
      }),
    enabled: dataVersion !== null && instrument !== null && from !== null && to !== null,
    placeholderData: keepPrevious
      ? (previous, previousQuery) =>
          previousQuery?.queryKey[1] === instrument && previousQuery?.queryKey[6] === dataVersion ? previous : undefined
      : undefined,
  })
}

export function useSessions(dataVersion: number | null, instrument: string | null, from: number | null, to: number | null) {
  return useQuery({
    queryKey: ['sessions', instrument, from, to, dataVersion],
    queryFn: () =>
      api.getSessions({ instrument: instrument as string, from: from as number, to: to as number, data_version: dataVersion as number }),
    enabled: dataVersion !== null && instrument !== null && from !== null && to !== null,
  })
}

// `filters` (F6) only does anything for a manual run: the backend narrows the
// stats to the same journal slice (tag/setup/grade/session/hour) the trade
// list is filtered to. Part of the query key, so each slice caches on its own.
export function useStats(runId: string | null, scope: StatsScope, filters?: TradeQueryParams) {
  return useQuery({
    queryKey: filters && Object.values(filters).some((v) => v !== undefined) ? ['stats', runId, scope, filters] : ['stats', runId, scope],
    queryFn: () => api.getStats(runId as string, scope, filters),
    enabled: runId !== null,
  })
}

// FXR_SPEC.md phase F6: Monte Carlo over a run's/session's realized trade
// sequence (propbt.sim.monte_carlo.run_trade_sequence_monte_carlo). Seeded,
// so the same inputs always return the same distribution.
export function useMonteCarlo(
  runId: string | null,
  params: { method: 'bootstrap' | 'shuffle'; n_sims: number; seed: number } & TradeQueryParams,
  enabled = true,
) {
  return useQuery({
    queryKey: ['monte-carlo', runId, params],
    queryFn: () => api.getMonteCarlo(runId as string, params),
    enabled: runId !== null && enabled,
    // A 400 here means "no trades in this scope" -- not worth retrying.
    retry: false,
  })
}

// Equity/drawdown curve, honestly downsampled server-side
// (bundle_reader._compress_equity) -- never scoped by IS/OOS, since it's
// the one continuous trajectory that actually happened (see ChartPage's
// day-window comment for the same "server computes it" principle).
// from/to are optional: omitted (Dashboard/Risk pages) means the full run;
// passed (ChartPage's replay live readout) scopes to just the visible
// window, so the readout doesn't pull hundreds of thousands of rows for a
// single trade's replay.
export function useEquity(runId: string | null, maxPoints = 3000, from?: number | null, to?: number | null) {
  return useQuery({
    queryKey: ['equity', runId, maxPoints, from ?? null, to ?? null],
    queryFn: () =>
      api.getEquity(runId as string, {
        max_points: maxPoints,
        from: from ?? undefined,
        to: to ?? undefined,
      }),
    enabled: runId !== null,
  })
}

// Per-day worst distance-to-MLL, computed server-side over the full
// uncompressed equity series (bundle_reader.list_daily_risk) -- the
// intraday minimum could fall on a bar the /equity endpoint's own
// decimation drops, so this is deliberately a separate, exact aggregate.
export function useDailyRisk(runId: string | null) {
  return useQuery({
    queryKey: ['daily_risk', runId],
    queryFn: () => api.getDailyRisk(runId as string),
    enabled: runId !== null,
  })
}

// Computed server-side by reusing propbt.data.indicators directly (VIZ_SPEC
// section 6/8) -- never recomputed in the browser.
export function useIndicators(
  dataVersion: number | null,
  instrument: string | null,
  tf: string,
  from: number | null,
  to: number | null,
  which: IndicatorName[],
) {
  return useQuery({
    queryKey: ['indicators', instrument, tf, from, to, which, dataVersion],
    queryFn: () =>
      api.getIndicators({
        instrument: instrument as string,
        tf,
        from: from as number,
        to: to as number,
        which: which.join(','),
        data_version: dataVersion as number,
      }),
    enabled: dataVersion !== null && instrument !== null && from !== null && to !== null && which.length > 0,
  })
}

// Whether the optional "Summarize this run" AI insight is configured on the
// backend (POLISH_ROADMAP Phase P5) -- lets CompassPanel disable/hide the
// button up front instead of only finding out on click. A long staleTime
// is fine: this only flips when the backend's ANTHROPIC_API_KEY changes,
// which never happens mid-session.
// Which data is mounted is fixed for the life of the backend process, so one fetch per page load is enough.
export function useHealth() {
  return useQuery({ queryKey: ['health'], queryFn: api.getHealth, staleTime: Infinity, retry: false })
}

export function useAiStatus() {
  return useQuery({ queryKey: ['ai-status'], queryFn: api.getAiStatus, staleTime: 5 * 60 * 1000 })
}

// A button-triggered POST, not data to keep in sync -- a mutation, not a
// query (VIZ_SPEC section 6's contract is otherwise all-GET; see
// client.ts's postRequest comment for why this is the one exception).
// Sends only already-aggregated stats (the scope's StatsResponse), never
// raw trades/bars, to the backend, which forwards them to Claude.
export function useSummarizeRun() {
  return useMutation({
    mutationFn: ({ runId, scope }: { runId: string; scope: StatsScope }) => api.summarizeRun(runId, scope),
  })
}

// FXR_SPEC.md phase F1: manual-backtest sessions. Named useBtSession* (not
// useSession*) throughout -- useSessions above already means trading-
// session windows, an unrelated concept.
export function useBtSessions(includeArchived = false) {
  return useQuery({
    queryKey: ['bt-sessions', includeArchived],
    queryFn: () => api.listBtSessions(includeArchived),
  })
}

export function useSessionSetupOptions(enabled = true) {
  return useQuery({
    queryKey: ['bt-session-setup-options'],
    queryFn: () => api.getSessionSetupOptions(),
    staleTime: Infinity, // data ranges and presets only change with a data refresh
    enabled,
  })
}

export function useHomeOverview() {
  return useQuery({
    queryKey: ['bt-home'],
    queryFn: () => api.getHomeOverview(),
  })
}

export function useBtSession(sessionId: string | null) {
  return useQuery({
    queryKey: ['bt-session', sessionId],
    queryFn: () => api.getBtSession(sessionId as string),
    enabled: sessionId !== null,
  })
}

export function useCreateBtSession() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CreateSessionRequest) => api.createBtSession(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

// Whether a save moved anything a decision record shows: a new record, or the broker completing
// one (the fill on the bar after the decision, a rejection, an exit). The counts alone miss a
// fill, which completes an existing record without adding one.
export function decisionsMoved(before: AutopilotState | null | undefined, after: AutopilotState | null | undefined): boolean {
  if (!after) return false
  const d0 = before?.decisions
  const d1 = after.decisions
  return (
    d0?.entry !== d1.entry ||
    d0?.skip !== d1.skip ||
    d0?.exit !== d1.exit ||
    (before?.trades ?? 0) !== after.trades ||
    (before?.rejections ?? 0) !== after.rejections ||
    (before?.pending.length ?? 0) !== after.pending.length ||
    (before?.position?.entry_time ?? null) !== (after.position?.entry_time ?? null)
  )
}

// Fired on a debounce as replay steps forward (see SessionWorkspace) --
// updates the cached session in place rather than invalidating, so the
// list/detail queries don't refetch on every cursor step.
export function useUpdateBtSessionCursor() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      sessionId,
      cursorTime,
      positions,
      workingOrders,
    }: {
      sessionId: string
      cursorTime: number
      positions?: PersistedPosition[]
      workingOrders?: PersistedWorkingOrder[]
    }) => api.updateBtSessionCursor(sessionId, cursorTime, positions ?? [], workingOrders ?? []),
    onSuccess: (updated) => {
      // A save can carry bot trades the engine closed on the bars it just revealed (G10):
      // the journal, the verdict and the analytics must be re-read when their number moved.
      const before = queryClient.getQueryData<BacktestSessionDetail>(['bt-session', updated.id])
      queryClient.setQueryData(['bt-session', updated.id], updated)
      if (decisionsMoved(before?.autopilot, updated.autopilot)) {
        void queryClient.invalidateQueries({ queryKey: ['bt-session-decisions', updated.id] })
      }
      if ((before?.autopilot?.trades ?? 0) !== (updated.autopilot?.trades ?? 0)) {
        void queryClient.invalidateQueries({ queryKey: ['bt-session-trades', updated.id] })
        void queryClient.invalidateQueries({ queryKey: ['stats'] })
        void queryClient.invalidateQueries({ queryKey: ['manual-analytics'] })
        void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
      }
    },
  })
}

// G10: the strategy configs Autopilot can run (and why one cannot).
export function useAutopilotConfigs() {
  return useQuery({
    queryKey: ['autopilot-configs'],
    queryFn: () => api.getAutopilotConfigs(),
    staleTime: 60_000,
  })
}

// Switch Autopilot on/off for a session. Returns the updated session (the run's state).
export function useSetAutopilot() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: SetAutopilotRequest }) =>
      api.setBtSessionAutopilot(sessionId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(['bt-session', updated.id], updated)
      void queryClient.invalidateQueries({ queryKey: ['bt-session-trades', updated.id] })
      void queryClient.invalidateQueries({ queryKey: ['bt-session-decisions', updated.id] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['manual-analytics'] })
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

// G10b: the strategy's decision records for a session, up to its cursor. The list is the
// brief form (no inputs); `useDecisionRecord` reads one in full for the panel. Refetched
// when the run's counts change (see useUpdateBtSessionCursor).
export function useSessionDecisions(sessionId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ['bt-session-decisions', sessionId],
    queryFn: () => api.getBtSessionDecisions(sessionId as string, true),
    enabled: sessionId !== null && enabled,
    staleTime: Infinity,
  })
}

export function useDecisionRecord(sessionId: string | null, decisionId: string | null) {
  return useQuery({
    queryKey: ['bt-session-decision', sessionId, decisionId],
    queryFn: () => api.getBtSessionDecision(sessionId as string, decisionId as string),
    enabled: sessionId !== null && decisionId !== null,
    staleTime: 30_000,
  })
}

// G10b: run compare. The results are stored with the session; running one is a POST.
export function useCompares(sessionId: string | null) {
  return useQuery({
    queryKey: ['bt-session-compares', sessionId],
    queryFn: () => api.listCompares(sessionId as string),
    enabled: sessionId !== null,
  })
}

// What the compare would cost (window and expected time), asked while the editor is valid.
export function useCompareEstimate(sessionId: string | null, body: CompareRequest | null) {
  return useQuery({
    queryKey: ['bt-session-compare-estimate', sessionId, body],
    queryFn: () => api.estimateCompare(sessionId as string, body as CompareRequest),
    enabled: sessionId !== null && body !== null,
    staleTime: 30_000,
    retry: false,
  })
}

// The session's compare jobs, newest first. Polled while one is running.
export function useCompareJobs(sessionId: string | null) {
  return useQuery({
    queryKey: ['bt-session-compare-jobs', sessionId],
    queryFn: () => api.listCompareJobs(sessionId as string),
    enabled: sessionId !== null,
    refetchInterval: (query) => (query.state.data?.some((j) => j.status === 'running') ? 600 : false),
  })
}

export function useStartCompare() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: CompareRequest }) => api.startCompare(sessionId, body),
    onSuccess: (_job, { sessionId }) => {
      void queryClient.invalidateQueries({ queryKey: ['bt-session-compare-jobs', sessionId] })
    },
  })
}

export function useCancelCompare() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, jobId }: { sessionId: string; jobId: string }) => api.cancelCompareJob(sessionId, jobId),
    onSuccess: (_job, { sessionId }) => {
      void queryClient.invalidateQueries({ queryKey: ['bt-session-compare-jobs', sessionId] })
    },
  })
}

// Opens a compared run as a replay session (a fresh session with that config on Autopilot).
export function useOpenCompareRun() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, compareId, key }: { sessionId: string; compareId: string; key: string }) =>
      api.openCompareRun(sessionId, compareId, key),
    onSuccess: (_session, { sessionId }) => {
      void queryClient.invalidateQueries({ queryKey: ['bt-session-compares', sessionId] })
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

export function useArchiveBtSession() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (sessionId: string) => api.archiveBtSession(sessionId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

// FXR_SPEC.md phase F2: journaled manual trades. The session's own trades,
// not to be confused with useTrades (an automated-backtest run's trades).
export function useBtSessionTrades(sessionId: string | null) {
  return useQuery({
    queryKey: ['bt-session-trades', sessionId],
    queryFn: () => api.getBtSessionTrades(sessionId as string),
    enabled: sessionId !== null,
  })
}

// Closing a position: journals the trade AND applies its net PnL to the
// account balance server-side in one round trip (see record_trade in
// bt_session_service.py) -- refreshes both the trades list and the session
// itself (for the new balance), rather than trusting a locally-guessed one.
export function useCreateManualTrade() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: CreateManualTradeRequest }) =>
      api.createManualTrade(sessionId, body),
    onSuccess: (result, { sessionId }) => {
      queryClient.setQueryData(['bt-session', sessionId], result.session)
      void queryClient.invalidateQueries({ queryKey: ['bt-session-trades', sessionId] })
      // A closed trade can resolve a Topstep Combine -- refresh its verdict.
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['manual-analytics'] })
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

// FXR_V2_SPEC.md G1: per-session settings edited in place (the Quick quantity
// box, the display name) -- the response is written straight into the cache.
export function useUpdateBtSessionSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: UpdateSessionSettingsRequest }) =>
      api.updateBtSessionSettings(sessionId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(['bt-session', updated.id], updated)
      void queryClient.invalidateQueries({ queryKey: ['bt-sessions'] })
    },
  })
}

// FXR_SPEC.md section C, phase F5: session-level journal notes.
export function useUpdateBtSessionNotes() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, notes }: { sessionId: string; notes: string }) =>
      api.updateBtSessionNotes(sessionId, notes),
    onSuccess: (updated) => {
      queryClient.setQueryData(['bt-session', updated.id], updated)
    },
  })
}

// Shared by every mutation below that returns the single updated ManualTrade
// (updateTradeJournal/addTradeScreenshot/deleteTradeScreenshot) -- splices
// the server-authoritative trade into the cached list in place rather than
// invalidating, so an edit doesn't flash a refetch.
function spliceUpdatedTrade(queryClient: ReturnType<typeof useQueryClient>, sessionId: string, updated: ManualTrade) {
  queryClient.setQueryData(['bt-session-trades', sessionId], (prev: ManualTrade[] | undefined) =>
    (prev ?? []).map((t) => (t.trade_id === updated.trade_id ? updated : t)),
  )
}

// Notes/tags/setup_name/grade on an already-journaled trade. Screenshots
// are NOT here -- see useAddTradeScreenshot/useDeleteTradeScreenshot below.
export function useUpdateTradeJournal() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      sessionId,
      tradeId,
      body,
    }: {
      sessionId: string
      tradeId: number
      body: UpdateTradeJournalRequest
    }) => api.updateTradeJournal(sessionId, tradeId, body),
    onSuccess: (updated, { sessionId }) => spliceUpdatedTrade(queryClient, sessionId, updated),
  })
}

// FXR_SPEC.md section C, phase F5: adds/removes one screenshot at a time,
// each call returning the trade's full, server-authoritative screenshots
// list -- unlike tags (see JournalPanel.tsx's own comment on why THOSE
// draft locally to avoid a lost-update race), these never need a client-
// side "next array" merge: the server always computes the new list itself
// from whatever it has on disk, so there's nothing for two rapid calls to
// race over.
export function useAddTradeScreenshot() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      sessionId,
      tradeId,
      body,
    }: {
      sessionId: string
      tradeId: number
      body: AddScreenshotRequest
    }) => api.addTradeScreenshot(sessionId, tradeId, body),
    onSuccess: (updated, { sessionId }) => spliceUpdatedTrade(queryClient, sessionId, updated),
  })
}

export function useDeleteTradeScreenshot() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      sessionId,
      tradeId,
      screenshotId,
    }: {
      sessionId: string
      tradeId: number
      screenshotId: string
    }) => api.deleteTradeScreenshot(sessionId, tradeId, screenshotId),
    onSuccess: (updated, { sessionId }) => spliceUpdatedTrade(queryClient, sessionId, updated),
  })
}

// FXR_V2_SPEC.md section 6 (G7): the economic calendar's schedule between two times
// (unix seconds). Only when / which / how important -- never an outcome.
// G8: the Analytics page. Both are keyed by the scope's run id and the instrument
// filter; a new journaled trade invalidates them through ['manual-analytics'].
export function useAnalyticsSummary(runId: string | null, instrument: string | null) {
  return useQuery({
    queryKey: ['manual-analytics', 'summary', runId, instrument],
    queryFn: () => api.getAnalyticsSummary(runId as string, instrument),
    enabled: runId !== null,
  })
}

export function useRrSimulator(runId: string | null, instrument: string | null) {
  return useQuery({
    queryKey: ['manual-analytics', 'rr', runId, instrument],
    queryFn: () => api.getRrSimulator(runId as string, instrument),
    enabled: runId !== null,
  })
}

// The prop-rules modal's numbers. `openPnl` is the sim broker's float at `cursorTime`;
// the server judges it (PropRulesTracker). Refetched when either changes.
export function usePropRulesStatus(sessionId: string | null, openPnl: number, cursorTime: number | null, tradeCount: number) {
  return useQuery({
    queryKey: ['manual-analytics', 'prop-rules', sessionId, openPnl, cursorTime, tradeCount],
    queryFn: () => api.getPropRulesStatus(sessionId as string, { open_pnl: openPnl, cursor_time: cursorTime ?? undefined }),
    enabled: sessionId !== null,
    placeholderData: (previous) => previous,
  })
}

export function useNewsEvents(from: number | null, to: number | null) {
  return useQuery({
    queryKey: ['news-events', from, to],
    queryFn: () => api.getNewsEvents({ from: from as number, to: to as number }),
    enabled: from !== null && to !== null,
    staleTime: Infinity,
  })
}


// ---- Eval Lab (#39) ----

export function useEvalLabStrategies() {
  return useQuery({ queryKey: ['eval-lab', 'strategies'], queryFn: api.getEvalLabStrategies, retry: false })
}

export function useEvalLabIdeas() {
  return useQuery({ queryKey: ['eval-lab', 'ideas'], queryFn: api.getEvalLabIdeas, retry: false })
}

export function useEvalLabResults() {
  return useQuery({ queryKey: ['eval-lab', 'results'], queryFn: api.getEvalLabResults, retry: false })
}

export function useEvalLabResult(job: string | null) {
  return useQuery({ queryKey: ['eval-lab', 'result', job], queryFn: () => api.getEvalLabResult(job as string), enabled: !!job })
}

export function useEvalLabGrid(job: string | null) {
  return useQuery({ queryKey: ['eval-lab', 'grid', job], queryFn: () => api.getEvalLabGrid(job as string), enabled: !!job })
}

export function useEvalLabConfig(job: string | null, configId: string | null) {
  return useQuery({
    queryKey: ['eval-lab', 'config', job, configId],
    queryFn: () => api.getEvalLabConfig(job as string, configId as string),
    enabled: !!job && !!configId,
  })
}

export function useEvalLabSample(job: string | null, configId: string | null, outcome: 'passed' | 'failed') {
  return useQuery({
    queryKey: ['eval-lab', 'sample', job, configId, outcome],
    queryFn: () => api.getEvalLabSample(job as string, configId as string, outcome),
    enabled: !!job && !!configId,
    retry: false,
    staleTime: Infinity,
  })
}

/** The job's state, every 1.5 s while it is queued or running, then not at all. Right after a start the job has not
 * written its state file yet (a 404): keep asking for a little while rather than giving up on the first miss. */
export function useEvalLabJob(job: string | null) {
  return useQuery({
    queryKey: ['eval-lab', 'job', job],
    queryFn: () => api.getEvalLabJob(job as string),
    enabled: !!job,
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (status === 'queued' || status === 'running') return 1500
      return status === undefined && query.state.errorUpdateCount < 20 ? 1000 : false
    },
  })
}

export function useEvalLabPreview(spec: EvalLabSpec | null) {
  return useQuery({
    queryKey: ['eval-lab', 'preview', spec],
    queryFn: () => api.previewEvalLabJob(spec as EvalLabSpec),
    enabled: !!spec,
    retry: false,
    placeholderData: keepPreviousData,
  })
}

export function useStartEvalLabJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (spec: EvalLabSpec) => api.startEvalLabJob(spec),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['eval-lab'] }),
  })
}

export function useCancelEvalLabJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (job: string) => api.cancelEvalLabJob(job),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['eval-lab', 'job'] }),
  })
}

export function useEvalLabImports() {
  return useQuery({ queryKey: ['eval-lab', 'imports'], queryFn: api.getEvalLabImports, retry: false })
}

export function useImportEvalLabList() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ file, params }: { file: File; params: EvalLabImportParams }) => api.importEvalLabList(file, params),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['eval-lab'] }),
  })
}

export function useDeleteEvalLabImport() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.deleteEvalLabImport(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['eval-lab'] }),
  })
}
