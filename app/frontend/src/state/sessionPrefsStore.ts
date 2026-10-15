// FXR_V2_SPEC.md section 2 (G1): per-viewer preferences of the session
// workspace shell -- the smooth-candles option (G5; the step size and chart
// timeframe are per SESSION now and live on it), the
// bottom bar's hide-trades / hide-balances eyes, and the trade panel's open
// state and height. Persisted to localStorage like the other view-state
// stores; none of it is session data (that lives on the backend).
import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { KLCandleType } from '../chart/kl/ChartKL'
import type { BalanceBasis } from '../chart/orderTicket'
import { ALL_DECISION_KINDS, type DecisionFilters, type PauseMode } from '../chart/decisions'

export const PANEL_MIN_HEIGHT = 96
export const PANEL_DEFAULT_HEIGHT = 192
// The panel may take at most this fraction of the viewport height.
export const PANEL_MAX_VIEWPORT_FRACTION = 0.6

export type TradePanelTab = 'positions' | 'orders' | 'history'

export function clampPanelHeight(height: number, viewportHeight: number): number {
  const max = Math.max(PANEL_MIN_HEIGHT, Math.floor(viewportHeight * PANEL_MAX_VIEWPORT_FRACTION))
  return Math.max(PANEL_MIN_HEIGHT, Math.min(max, Math.round(height)))
}

interface SessionPrefsState {
  // G5: glide the forming candle between steps during auto-play. Cosmetic only.
  smoothCandles: boolean
  setSmoothCandles: (v: boolean) => void
  candleType: KLCandleType
  setCandleType: (t: KLCandleType) => void
  hideTrades: boolean
  setHideTrades: (v: boolean) => void
  hideBalances: boolean
  setHideBalances: (v: boolean) => void
  panelOpen: boolean
  setPanelOpen: (v: boolean) => void
  panelHeight: number
  setPanelHeight: (h: number) => void
  panelTab: TradePanelTab
  setPanelTab: (t: TradePanelTab) => void
  // G10b: the strategy's decisions on the chart (Autopilot): which kinds, and whether
  // auto-play stops at each entry / skip so it can be studied.
  showDecisions: boolean
  setShowDecisions: (v: boolean) => void
  decisionKinds: DecisionFilters
  setDecisionKinds: (k: DecisionFilters) => void
  pauseMode: PauseMode
  setPauseMode: (m: PauseMode) => void
  // The Place Order dialog's balance basis (FXR_V2_SPEC.md 3.5): what a risk
  // percentage is a percentage OF. Remembered between orders.
  riskBasis: BalanceBasis
  setRiskBasis: (b: BalanceBasis) => void
}

export const useSessionPrefsStore = create<SessionPrefsState>()(
  persist(
    (set) => ({
      smoothCandles: false,
      setSmoothCandles: (smoothCandles) => set({ smoothCandles }),
      candleType: 'candle_solid',
      setCandleType: (candleType) => set({ candleType }),
      hideTrades: false,
      setHideTrades: (hideTrades) => set({ hideTrades }),
      hideBalances: false,
      setHideBalances: (hideBalances) => set({ hideBalances }),
      panelOpen: false,
      setPanelOpen: (panelOpen) => set({ panelOpen }),
      panelHeight: PANEL_DEFAULT_HEIGHT,
      setPanelHeight: (panelHeight) => set({ panelHeight }),
      panelTab: 'positions',
      setPanelTab: (panelTab) => set({ panelTab }),
      showDecisions: true,
      setShowDecisions: (showDecisions) => set({ showDecisions }),
      decisionKinds: ALL_DECISION_KINDS,
      setDecisionKinds: (decisionKinds) => set({ decisionKinds }),
      pauseMode: 'off',
      setPauseMode: (pauseMode) => set({ pauseMode }),
      riskBasis: 'current',
      setRiskBasis: (riskBasis) => set({ riskBasis }),
    }),
    { name: 'propbt-viz:session-prefs' },
  ),
)
