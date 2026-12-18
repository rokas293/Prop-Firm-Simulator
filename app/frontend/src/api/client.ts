import type {
  AddScreenshotRequest,
  AiStatusResponse,
  AnalyticsSummary,
  AutopilotConfigInfo,
  Bar,
  BacktestSessionDetail,
  BacktestSessionSummary,
  BrowserDrawingsImport,
  BrowserDrawingsImportResult,
  CompareEstimate,
  CompareJob,
  CompareRequest,
  CompareResult,
  CreateManualTradeRequest,
  CreateSessionRequest,
  DailyRiskPoint,
  HealthResponse,
  HomeOverview,
  EquityPoint,
  IndicatorResponse,
  ManualTrade,
  MonteCarloResponse,
  NewsEvent,
  EvalLabConfigDetail,
  EvalLabIdea,
  EvalLabImport,
  EvalLabImportDeleted,
  EvalLabImportParams,
  EvalLabJob,
  EvalLabPreview,
  EvalLabResult,
  EvalLabResultLine,
  EvalLabGridRow,
  EvalLabSample,
  EvalLabSpec,
  EvalLabStrategy,
  PassLabConfigDetail,
  PassLabGridRow,
  PassLabSampleJob,
  PassLabStatus,
  PassLabTop10,
  PersistedPosition,
  PersistedWorkingOrder,
  PropRulesStatus,
  RecordTradeResponse,
  RunMeta,
  RrSimulatorResponse,
  RunSummary,
  DecisionRecord,
  SessionDecisions,
  SessionDrawingsDoc,
  SetAutopilotRequest,
  SessionSetupOptions,
  SessionWindow,
  StatsResponse,
  SummarizeResponse,
  TradeRecord,
  UpdateSessionDrawingsRequest,
  UpdateSessionNotesRequest,
  UpdateSessionSettingsRequest,
  UpdateSessionStateRequest,
  UpdateTradeJournalRequest,
  UpdateWorkspaceDrawingsRequest,
  WorkspaceDrawingsDoc,
} from './types'
import { usePerfStore } from '../state/perfStore'

export type QueryParams = Record<string, string | number | undefined>

// Exported for direct unit testing (same "pure helper, testable without
// mounting anything" pattern as drawingOverlays.ts's measureLabel) -- every
// API call goes through this, so a query-string bug here would be silent
// and app-wide.
export function buildQuery<T extends QueryParams>(params?: T): string {
  if (!params) return ''
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
  return parts.length ? `?${parts.join('&')}` : ''
}

// Timed for the perf HUD (POLISH_ROADMAP Phase P4) -- recordFetch no-ops
// when the HUD is off (see perfStore.ts), so this costs one timestamp read
// per request in the common case.
async function request<T, P extends QueryParams = QueryParams>(path: string, params?: P): Promise<T> {
  const startedAt = performance.now()
  const res = await fetch(`/api${path}${buildQuery(params)}`)
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText} for ${path}`)
  }
  const data = (await res.json()) as T
  usePerfStore.getState().recordFetch(path, performance.now() - startedAt)
  return data
}

// The one POST in this API (POLISH_ROADMAP Phase P5's "Summarize this run")
// -- everything else is a read, so this doesn't warrant generalizing
// request() into a full HTTP-method-aware client for a single call site.
async function postRequest<T, P extends QueryParams = QueryParams>(path: string, params?: P): Promise<T> {
  const startedAt = performance.now()
  const res = await fetch(`/api${path}${buildQuery(params)}`, { method: 'POST' })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(detail?.detail ?? `${res.status} ${res.statusText} for ${path}`)
  }
  const data = (await res.json()) as T
  usePerfStore.getState().recordFetch(path, performance.now() - startedAt)
  return data
}

// FXR_SPEC.md phase F1 needs JSON request bodies (session create/cursor
// update) -- postRequest above only ever sent query params (its one call
// site, summarizeRun, has no body). A separate pair rather than widening
// postRequest, since every existing call site still expects query-params
// semantics and this shouldn't risk changing them.
async function sendJson<T, B>(path: string, method: 'POST' | 'PATCH', body: B, keepalive = false): Promise<T> {
  const startedAt = performance.now()
  const res = await fetch(`/api${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    // A save fired as the page is going away must outlive it (drawingsSync).
    keepalive,
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(detail?.detail ?? `${res.status} ${res.statusText} for ${path}`)
  }
  const data = (await res.json()) as T
  usePerfStore.getState().recordFetch(path, performance.now() - startedAt)
  return data
}

// FXR_SPEC.md section C, phase F5: deleting a screenshot has no body at
// all -- its own tiny method rather than widening sendJson for a no-body
// case.
/** The Eval Lab API answers refusals in words (`detail`), sometimes with a reconciliation report beside them. */
export class LabApiError extends Error {
  constructor(public status: number, message: string, public report?: unknown) {
    super(message)
  }
}

async function labRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const startedAt = performance.now()
  const res = await fetch(`/api/eval-lab${path}`, init)
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = body?.detail
    if (typeof detail === 'string') throw new LabApiError(res.status, detail)
    if (detail && typeof detail.message === 'string') throw new LabApiError(res.status, detail.message, detail.reconciliation)
    throw new LabApiError(res.status, `${res.status} ${res.statusText}`)
  }
  const data = (await res.json()) as T
  usePerfStore.getState().recordFetch(`/eval-lab${path}`, performance.now() - startedAt)
  return data
}

const jsonBody = (body: unknown): RequestInit => ({
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})

async function deleteRequest<T>(path: string): Promise<T> {
  const startedAt = performance.now()
  const res = await fetch(`/api${path}`, { method: 'DELETE' })
  if (!res.ok) {
    const detail = await res.json().catch(() => null)
    throw new Error(detail?.detail ?? `${res.status} ${res.statusText} for ${path}`)
  }
  const data = (await res.json()) as T
  usePerfStore.getState().recordFetch(path, performance.now() - startedAt)
  return data
}

export const api = {
  getEvalLabStrategies: () => labRequest<EvalLabStrategy[]>('/strategies'),
  getEvalLabIdeas: () => labRequest<EvalLabIdea[]>('/ideas'),
  getEvalLabResults: () => labRequest<EvalLabResultLine[]>('/results'),
  getEvalLabResult: (job: string) => labRequest<EvalLabResult>(`/results/${job}`),
  getEvalLabGrid: (job: string) => labRequest<EvalLabGridRow[]>(`/results/${job}/grid`),
  getEvalLabConfig: (job: string, configId: string) =>
    labRequest<EvalLabConfigDetail>(`/results/${job}/configs/${encodeURIComponent(configId)}`),
  getEvalLabSample: (job: string, configId: string, outcome: 'passed' | 'failed') =>
    labRequest<EvalLabSample>(`/results/${job}/configs/${encodeURIComponent(configId)}/sample/${outcome}`),
  getEvalLabJob: (job: string) => labRequest<EvalLabJob>(`/jobs/${job}`),
  previewEvalLabJob: (spec: EvalLabSpec) => labRequest<EvalLabPreview>('/jobs/preview', jsonBody(spec)),
  startEvalLabJob: (spec: EvalLabSpec) => labRequest<{ id: string; pid: number }>('/jobs', jsonBody(spec)),
  cancelEvalLabJob: (job: string) => labRequest<EvalLabJob>(`/jobs/${job}/cancel`, { method: 'POST' }),
  getEvalLabImports: () => labRequest<EvalLabImport[]>('/imports'),
  importEvalLabList: (file: Blob, params: EvalLabImportParams) => labRequest<EvalLabImport>(
    `/imports?${new URLSearchParams({ ...params, data_version: String(params.data_version), bar_minutes: String(params.bar_minutes) })}`,
    { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file },
  ),
  deleteEvalLabImport: (id: string) => labRequest<EvalLabImportDeleted>(`/imports/${id}`, { method: 'DELETE' }),
  getPassLabStatus: () => request<PassLabStatus>('/pass-lab/status'),
  getPassLabGrid: (symbol: string) => request<PassLabGridRow[]>(`/pass-lab/instruments/${symbol}/grid`),
  getPassLabTop10: (symbol: string) => request<PassLabTop10>(`/pass-lab/instruments/${symbol}/top10`),
  getPassLabConfig: (symbol: string, configId: string) =>
    request<PassLabConfigDetail>(`/pass-lab/instruments/${symbol}/configs/${encodeURIComponent(configId)}`),
  requestPassLabSample: (symbol: string, configId: string, outcome: 'passed' | 'failed') =>
    postRequest<PassLabSampleJob>(`/pass-lab/instruments/${symbol}/configs/${encodeURIComponent(configId)}/samples/${outcome}`),
  listRuns: () => request<RunSummary[]>('/runs'),
  getRun: (runId: string) => request<RunMeta>(`/runs/${runId}`),
  getTrades: <P extends QueryParams>(runId: string, params?: P) =>
    request<TradeRecord[], P>(`/runs/${runId}/trades`, params),
  getEquity: (runId: string, params?: QueryParams) => request<EquityPoint[]>(`/runs/${runId}/equity`, params),
  getStats: (runId: string, scope: 'all' | 'is' | 'oos' = 'all', filters?: QueryParams) =>
    request<StatsResponse>(`/runs/${runId}/stats`, { scope, ...filters }),
  getMonteCarlo: (runId: string, params?: QueryParams) =>
    request<MonteCarloResponse>(`/runs/${runId}/monte-carlo`, params),
  getBars: (params: QueryParams) => request<Bar[]>('/bars', params),
  getSessions: (params: QueryParams) => request<SessionWindow[]>('/sessions', params),
  getDailyRisk: (runId: string) => request<DailyRiskPoint[]>(`/runs/${runId}/daily_risk`),
  getIndicators: (params: QueryParams) => request<IndicatorResponse>('/indicators', params),
  // G5: the same indicators as a replay at `cursor` sees them -- computed by the
  // backend from 1m bars at or before the cursor, the partial candle included.
  getReplayIndicators: (params: QueryParams) => request<IndicatorResponse>('/indicators/replay', params),
  getHealth: () => request<HealthResponse>('/health'),
  getAiStatus: () => request<AiStatusResponse>('/ai/status'),
  summarizeRun: (runId: string, scope: 'all' | 'is' | 'oos' = 'oos') =>
    postRequest<SummarizeResponse>(`/runs/${runId}/summarize`, { scope }),
  // FXR_SPEC.md phase F1 -- routed under /bt-sessions, not /sessions
  // (getSessions above is the unrelated trading-session-windows endpoint).
  listBtSessions: (includeArchived = false) =>
    request<BacktestSessionSummary[]>('/bt-sessions', { include_archived: includeArchived ? 'true' : undefined }),
  getBtSession: (sessionId: string) => request<BacktestSessionDetail>(`/bt-sessions/${sessionId}`),
  // G6: the New session form's data ranges / presets, and the home page's numbers.
  getSessionSetupOptions: () => request<SessionSetupOptions>('/bt-sessions/setup-options'),
  getHomeOverview: () => request<HomeOverview>('/bt-sessions/home'),
  createBtSession: (body: CreateSessionRequest) => sendJson<BacktestSessionDetail, CreateSessionRequest>('/bt-sessions', 'POST', body),
  // F4: also carries the FULL current position/working-orders snapshot
  // (see UpdateSessionStateRequest's own comment) -- position/workingOrders
  // default to null/[] (flat) so F1/F2 call sites that only care about the
  // cursor don't need to change.
  updateBtSessionCursor: (
    sessionId: string,
    cursorTime: number,
    positions: PersistedPosition[] = [],
    workingOrders: PersistedWorkingOrder[] = [],
  ) =>
    sendJson<BacktestSessionDetail, UpdateSessionStateRequest>(`/bt-sessions/${sessionId}/cursor`, 'PATCH', {
      cursor_time: cursorTime,
      positions,
      working_orders: workingOrders,
    }),
  // G10: which strategy configs Autopilot can run, and switching it on/off for a session.
  getAutopilotConfigs: () => request<AutopilotConfigInfo[]>('/autopilot/configs'),
  setBtSessionAutopilot: (sessionId: string, body: SetAutopilotRequest) =>
    sendJson<BacktestSessionDetail, SetAutopilotRequest>(`/bt-sessions/${sessionId}/autopilot`, 'POST', body),
  // G10b: the strategy's decision records (brief = without each record's inputs), one in full,
  // and run compare (the engine offline over the session's window with 2-4 configs).
  getBtSessionDecisions: (sessionId: string, brief = true) =>
    request<SessionDecisions>(`/bt-sessions/${sessionId}/decisions`, { brief: brief ? 'true' : undefined }),
  getBtSessionDecision: (sessionId: string, decisionId: string) =>
    request<DecisionRecord>(`/bt-sessions/${sessionId}/decisions/${encodeURIComponent(decisionId)}`),
  listCompares: (sessionId: string) => request<CompareResult[]>(`/bt-sessions/${sessionId}/compare`),
  // G11b: a compare is a background job. Estimate it first, start it (returns the job), poll the
  // jobs, cancel one; the finished result is then an ordinary stored compare.
  estimateCompare: (sessionId: string, body: CompareRequest) =>
    sendJson<CompareEstimate, CompareRequest>(`/bt-sessions/${sessionId}/compare/estimate`, 'POST', body),
  startCompare: (sessionId: string, body: CompareRequest) =>
    sendJson<CompareJob, CompareRequest>(`/bt-sessions/${sessionId}/compare`, 'POST', body),
  listCompareJobs: (sessionId: string) => request<CompareJob[]>(`/bt-sessions/${sessionId}/compare/jobs`),
  cancelCompareJob: (sessionId: string, jobId: string) =>
    postRequest<CompareJob>(`/bt-sessions/${sessionId}/compare/jobs/${jobId}/cancel`),
  openCompareRun: (sessionId: string, compareId: string, key: string) =>
    postRequest<BacktestSessionDetail>(`/bt-sessions/${sessionId}/compare/${compareId}/runs/${key}/replay`),
  // G8: the Analytics page's aggregates and RR simulator (any manual run id), and
  // the prop-rules modal's live status (`open_pnl` is the sim broker's float).
  getAnalyticsSummary: (runId: string, instrument?: string | null) =>
    request<AnalyticsSummary>(`/manual-analytics/${runId}/summary`, { instrument: instrument ?? undefined }),
  getRrSimulator: (runId: string, instrument?: string | null) =>
    request<RrSimulatorResponse>(`/manual-analytics/${runId}/rr-simulator`, { instrument: instrument ?? undefined }),
  getPropRulesStatus: (sessionId: string, params: { open_pnl: number; cursor_time?: number }) =>
    request<PropRulesStatus>(`/manual-analytics/sessions/${sessionId}/prop-rules`, params),
  // G7: the economic calendar's schedule.
  getNewsEvents: (params: QueryParams) => request<NewsEvent[]>('/news-events', params),
  archiveBtSession: (sessionId: string) => postRequest<BacktestSessionDetail>(`/bt-sessions/${sessionId}/archive`),
  updateBtSessionNotes: (sessionId: string, notes: string) =>
    sendJson<BacktestSessionDetail, UpdateSessionNotesRequest>(`/bt-sessions/${sessionId}/notes`, 'PATCH', { notes }),
  updateBtSessionSettings: (sessionId: string, body: UpdateSessionSettingsRequest) =>
    sendJson<BacktestSessionDetail, UpdateSessionSettingsRequest>(`/bt-sessions/${sessionId}/settings`, 'PATCH', body),
  // G9b: a session's own drawings/layouts, the shared layer + style templates, and the
  // one-off import of what the first G9 kept in browser storage.
  getSessionDrawings: (sessionId: string) => request<SessionDrawingsDoc>(`/bt-sessions/${sessionId}/drawings`),
  updateSessionDrawings: (sessionId: string, body: UpdateSessionDrawingsRequest, keepalive = false) =>
    sendJson<SessionDrawingsDoc, UpdateSessionDrawingsRequest>(`/bt-sessions/${sessionId}/drawings`, 'PATCH', body, keepalive),
  getWorkspaceDrawings: () => request<WorkspaceDrawingsDoc>('/drawings'),
  updateWorkspaceDrawings: (body: UpdateWorkspaceDrawingsRequest, keepalive = false) =>
    sendJson<WorkspaceDrawingsDoc, UpdateWorkspaceDrawingsRequest>('/drawings', 'PATCH', body, keepalive),
  importBrowserDrawings: (body: BrowserDrawingsImport) =>
    sendJson<BrowserDrawingsImportResult, BrowserDrawingsImport>('/drawings/import-browser', 'POST', body),
  getBtSessionTrades: (sessionId: string) => request<ManualTrade[]>(`/bt-sessions/${sessionId}/trades`),
  createManualTrade: (sessionId: string, body: CreateManualTradeRequest) =>
    sendJson<RecordTradeResponse, CreateManualTradeRequest>(`/bt-sessions/${sessionId}/trades`, 'POST', body),
  // FXR_SPEC.md section C, phase F5: journal-only fields on an already-
  // recorded trade -- a separate PATCH from createManualTrade above, which
  // is purely the sim broker's durable-storage write (never journal data).
  updateTradeJournal: (sessionId: string, tradeId: number, body: UpdateTradeJournalRequest) =>
    sendJson<ManualTrade, UpdateTradeJournalRequest>(`/bt-sessions/${sessionId}/trades/${tradeId}`, 'PATCH', body),
  // Screenshots are their own endpoints, not part of updateTradeJournal --
  // the backend writes the decoded image to its own file rather than
  // embedding it in trades.json (see AddScreenshotRequest's own comment).
  // Both return the updated ManualTrade (server-authoritative, including
  // the new/remaining screenshots list), same shape as updateTradeJournal.
  addTradeScreenshot: (sessionId: string, tradeId: number, body: AddScreenshotRequest) =>
    sendJson<ManualTrade, AddScreenshotRequest>(`/bt-sessions/${sessionId}/trades/${tradeId}/screenshots`, 'POST', body),
  deleteTradeScreenshot: (sessionId: string, tradeId: number, screenshotId: string) =>
    deleteRequest<ManualTrade>(`/bt-sessions/${sessionId}/trades/${tradeId}/screenshots/${screenshotId}`),
}
