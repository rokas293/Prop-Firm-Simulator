// Single source of truth for every keyboard shortcut in the app
// (POLISH_ROADMAP Phase P6). Real key handlers (ChartPanel, CommandPalette,
// KeyboardShortcuts.tsx) and the "?" ShortcutsOverlay both read from this
// same SHORTCUTS array via isShortcut() -- so the overlay can never drift
// from what actually fires, which is the whole point of a *discoverable*
// shortcuts list. Pure and framework-free, same pattern as
// chart/tradeBracket.ts's density thresholds or chart/animateRange.ts's
// easing math: the logic is here, tested here, and every call site just
// asks "does this event match shortcut X."
import { PANEL_DEFS } from '../workspace/panelIds'

export interface Combo {
  key?: string // matched case-insensitively against KeyboardEvent.key
  code?: string // matched against KeyboardEvent.code (layout-independent -- used for digit shortcuts)
  shift?: boolean
  ctrlOrMeta?: boolean
  alt?: boolean
}

export interface ShortcutDef {
  id: string
  combos: Combo[]
  label: string
  description: string
  category: 'Chart' | 'Panels' | 'Global' | 'Drawing' | 'Session'
}

export function matchesCombo(e: KeyboardEvent, combo: Combo): boolean {
  if (combo.shift !== undefined && e.shiftKey !== combo.shift) return false
  if (combo.ctrlOrMeta !== undefined && (e.ctrlKey || e.metaKey) !== combo.ctrlOrMeta) return false
  if (combo.alt !== undefined && e.altKey !== combo.alt) return false
  if (combo.code) return e.code === combo.code
  if (combo.key) return e.key.toLowerCase() === combo.key.toLowerCase()
  return false
}

// Digit shortcuts (timeframe, panel-toggle) match on KeyboardEvent.code
// (e.g. "Digit1") rather than .key, since .key reports the *shifted*
// character ("!" for Shift+1 on a US layout) which varies by keyboard
// layout -- .code is the physical key regardless of layout or modifiers.
const TIMEFRAME_SHORTCUTS: ShortcutDef[] = ['1min', '5min', '15min', '1h'].map((tf, i) => ({
  id: `timeframe-${tf}`,
  combos: [{ code: `Digit${i + 1}`, shift: false }],
  label: `${i + 1}`,
  description: `Switch chart timeframe to ${tf}`,
  category: 'Chart' as const,
}))

// One toggle-panel shortcut per entry in PANEL_DEFS, generated rather than
// hardcoded so adding/removing a panel (as Compass was added in Phase P5)
// keeps the registry honest without a separate edit here.
const PANEL_TOGGLE_SHORTCUTS: ShortcutDef[] = PANEL_DEFS.map((def, i) => ({
  id: `toggle-panel-${def.id}`,
  combos: [{ code: `Digit${i + 1}`, shift: true }],
  label: `Shift+${i + 1}`,
  description: `Toggle the ${def.title} panel`,
  category: 'Panels' as const,
}))

// KL drawing-tool shortcuts (PART_A_REVISED_klinecharts.md Phase A2:
// "keyboard shortcuts for common tools") -- picked to avoid every key
// already bound above (r=replay, f=fitTrade, n/p=trade nav). The single
// source of truth for the key->tool mapping lives HERE (not in
// KLDrawingToolbar.tsx, which only consumes it) specifically so it can
// feed both the real dispatch (ChartPanel.tsx's keydown handler) and this
// registry -- previously it lived only in the toolbar component, wired to
// dispatch but invisible to the "?" overlay/Settings' shortcuts list
// (POLISH_ROADMAP Phase P6 audit: a working shortcut that isn't
// discoverable might as well not exist).
export const DRAWING_SHORTCUTS: Record<string, string> = {
  h: 'horizontalStraightLine',
  t: 'segment',
  z: 'klZone',
  m: 'klMeasure',
  b: 'brush',
}

// The tools' names for the "?" overlay. Kept here, not read from DRAWING_TOOLS, so the registry
// does not pull the chart engine into the app's entry chunk; shortcuts.test.ts pins them equal.
export const DRAWING_SHORTCUT_LABELS: Record<string, string> = {
  horizontalStraightLine: 'Horizontal',
  segment: 'Trend',
  klZone: 'Zone',
  klMeasure: 'Measure',
  brush: 'Brush',
}

const DRAWING_TOOL_SHORTCUTS: ShortcutDef[] = Object.entries(DRAWING_SHORTCUTS).map(([key, toolName]) => ({
  id: `draw-${toolName}`,
  combos: [{ key, shift: false }],
  label: key.toUpperCase(),
  description: `Draw: ${DRAWING_SHORTCUT_LABELS[toolName] ?? toolName}`,
  category: 'Drawing' as const,
}))


// FXR_SPEC.md phase F7b: trading + replay hotkeys for the manual session
// workspace. Dispatched by keyboard/useSessionHotkeys.ts, listed here so the
// "?" overlay shows them and the registry's conflict test covers them.
//
// Trading actions (buy / sell / close / close half / New Trade) REQUIRE Shift,
// so a stray letter can never place an order -- and, since the drawing keys
// (h/t/z/m/b) and chart keys (n/s/...) are pinned to shift:false above, the
// Shift+letter space is free. Ctrl/Meta/Alt are excluded on all of them so a
// browser chord (Ctrl+Shift+C = inspect element) never doubles as an order.
// Replay-flow keys (step, play/pause, speed) are plain, since they can't
// place or change an order.
//
// FXR_V2_SPEC.md 5 / G4: FX Replay's map (Ctrl+Space next candle; Alt+B / Alt+N /
// Alt+M new limit / stop / market order; Alt+, new order; Alt+1 play/pause;
// Alt+2/3 speed; Alt+4/5 step size) was checked against Windows, Chrome and this
// registry, and adapted where it clashes. Per action:
//  - Next step: Ctrl+Space is the Windows input-language / IME toggle (and macOS's
//    input-source switch), so the OS can swallow it. Shift+Space steps instead
//    (Space plays, Shift+Space nudges: no Ctrl/Alt/Meta, nothing in Chrome binds
//    it but page-scroll, which we cancel). The existing "." stays as a one-hand key.
//  - Play/pause stays Space, speed stays [ and ]: Alt+1/2/3 would also fire the
//    chart's 1/2/3 timeframe keys (their combos do not exclude Alt), Alt+digit is
//    tab-switching in Chrome on Linux, and Option+digit types a glyph on macOS.
//  - Step size -/+: Shift+[ and Shift+] ({ and }), the same keys as speed one
//    modifier over, so "brackets are speed, braces are step size". FXR's Alt+4/5
//    clash the same way as Alt+1/2/3 above.
//  - New market / limit / stop order: Shift+M / Shift+L / Shift+T. FXR's Alt+M/B/N
//    do not open a menu in Chrome on Windows, but they would also fire this app's
//    plain M (measure), B (brush) and N (next trade) keys, Alt+letter is a menu
//    mnemonic in Firefox, Option+letter types a glyph on macOS, and B for limit /
//    N for stop is not guessable. The letters are mnemonic here and sit with
//    Shift+N (the order dialog) in the Shift family: a stray key can open a form,
//    never place an order.
//  - Open the Place Order dialog: Shift+N, unchanged (FXR's Alt+, would be a
//    plain-comma "step back" away from firing it).
const TRADE_MODS = { shift: true, ctrlOrMeta: false, alt: false } as const
const PLAIN_MODS = { shift: false, ctrlOrMeta: false, alt: false } as const

export const SESSION_SHORTCUT_IDS = [
  'sessionBuy',
  'sessionSell',
  'sessionClose',
  'sessionCloseHalf',
  'sessionNewTrade',
  'sessionStep',
  'sessionStepBack',
  'sessionNextDecision',
  'sessionPrevDecision',
  'sessionPlayPause',
  'sessionSpeedUp',
  'sessionSpeedDown',
  'sessionGranularityUp',
  'sessionGranularityDown',
  'sessionNewMarket',
  'sessionNewLimit',
  'sessionNewStop',
  'sessionPropRules',
] as const
export type SessionHotkeyAction = (typeof SESSION_SHORTCUT_IDS)[number]

const SESSION_SHORTCUTS: ShortcutDef[] = [
  { id: 'sessionBuy', combos: [{ key: 'b', ...TRADE_MODS }], label: 'Shift+B', description: 'Buy at market (session replay)', category: 'Session' },
  { id: 'sessionSell', combos: [{ key: 's', ...TRADE_MODS }], label: 'Shift+S', description: 'Sell at market (session replay)', category: 'Session' },
  { id: 'sessionClose', combos: [{ key: 'c', ...TRADE_MODS }], label: 'Shift+C', description: 'Close the open position', category: 'Session' },
  { id: 'sessionCloseHalf', combos: [{ key: 'h', ...TRADE_MODS }], label: 'Shift+H', description: 'Close half the open position', category: 'Session' },
  { id: 'sessionNewTrade', combos: [{ key: 'n', ...TRADE_MODS }], label: 'Shift+N', description: 'Open the order dialog', category: 'Session' },
  {
    id: 'sessionStep',
    combos: [{ key: '.', ...PLAIN_MODS }, { key: ' ', ...TRADE_MODS }],
    label: '. / Shift+Space',
    description: 'Step the replay forward one step',
    category: 'Session',
  },
  { id: 'sessionStepBack', combos: [{ key: ',', ...PLAIN_MODS }], label: ',', description: 'Step the replay back one bar (blocked by the discipline lock)', category: 'Session' },
  // G10b: Shift+. / Shift+, (matched on the physical key, like the brackets): the same keys as
  // step / step back one modifier over. They only do anything in a session with an Autopilot run.
  {
    id: 'sessionNextDecision',
    combos: [{ code: 'Period', ...TRADE_MODS }],
    label: 'Shift+.',
    description: 'Step bar by bar to the next Autopilot decision (needs an Autopilot run)',
    category: 'Session',
  },
  {
    id: 'sessionPrevDecision',
    combos: [{ code: 'Comma', ...TRADE_MODS }],
    label: 'Shift+,',
    description: 'Jump back to the previous Autopilot decision (blocked in prop and discipline-locked sessions)',
    category: 'Session',
  },
  { id: 'sessionPlayPause', combos: [{ key: ' ', ...PLAIN_MODS }], label: 'Space', description: 'Play / pause the replay', category: 'Session' },
  { id: 'sessionSpeedUp', combos: [{ code: 'BracketRight', ...PLAIN_MODS }], label: ']', description: 'Replay speed up', category: 'Session' },
  { id: 'sessionSpeedDown', combos: [{ code: 'BracketLeft', ...PLAIN_MODS }], label: '[', description: 'Replay speed down', category: 'Session' },
  { id: 'sessionGranularityUp', combos: [{ code: 'BracketRight', ...TRADE_MODS }], label: 'Shift+]', description: 'Step size up (1m, 3m, 5m, 15m, 30m, 1h, 4h)', category: 'Session' },
  { id: 'sessionGranularityDown', combos: [{ code: 'BracketLeft', ...TRADE_MODS }], label: 'Shift+[', description: 'Step size down', category: 'Session' },
  { id: 'sessionNewMarket', combos: [{ key: 'm', ...TRADE_MODS }], label: 'Shift+M', description: 'New market order: open the order dialog on Market', category: 'Session' },
  { id: 'sessionNewLimit', combos: [{ key: 'l', ...TRADE_MODS }], label: 'Shift+L', description: 'New limit order: open the order dialog on Limit', category: 'Session' },
  { id: 'sessionNewStop', combos: [{ key: 't', ...TRADE_MODS }], label: 'Shift+T', description: 'New stop order: open the order dialog on Stop', category: 'Session' },
  // G11c: Shift+R ("Rules"). It was Tab, which must always move focus. Shift+R is free in this
  // registry (plain R is the replay toggle) and in Chrome/Windows (only Ctrl+Shift+R binds it).
  { id: 'sessionPropRules', combos: [{ key: 'r', ...TRADE_MODS }], label: 'Shift+R', description: 'Open the prop rules (prop sessions)', category: 'Session' },
]

export function sessionHotkeyAction(e: KeyboardEvent): SessionHotkeyAction | null {
  return SESSION_SHORTCUT_IDS.find((id) => isShortcut(e, id)) ?? null
}

// Keys must never act while the user is typing (or, for Space on a focused
// button/link, while the browser is about to activate it natively).
export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  const tag = el?.tagName
  return tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || !!el?.isContentEditable
}

export const SHORTCUTS: ShortcutDef[] = [
  {
    id: 'nextTrade',
    combos: [{ key: 'ArrowRight' }, { key: 'n', shift: false }],
    label: '→ / N',
    description: 'Select the next trade',
    category: 'Chart',
  },
  {
    id: 'prevTrade',
    combos: [{ key: 'ArrowLeft' }, { key: 'p', shift: false }],
    label: '← / P',
    description: 'Select the previous trade',
    category: 'Chart',
  },
  {
    id: 'toggleReplay',
    combos: [{ key: 'r', shift: false }],
    label: 'R',
    description: 'Toggle replay mode',
    category: 'Chart',
  },
  {
    id: 'fitTrade',
    combos: [{ key: 'f', shift: false }],
    label: 'F',
    description: 'Ease the chart viewport to the selected trade',
    category: 'Chart',
  },
  {
    id: 'toggleFullscreen',
    combos: [{ key: 'd', shift: false }],
    label: 'D',
    description: 'Toggle distraction-free (full-screen) chart mode',
    category: 'Chart',
  },
  {
    id: 'setReplayStart',
    combos: [{ key: 's', shift: false }],
    label: 'S',
    description: 'Arm "click a bar to set the replay start point" (replay must be active)',
    category: 'Chart',
  },
  {
    // Display-only (REPLICA_AUDIT.md Top 10 #7): this is a mouse gesture
    // checked via MouseEvent.altKey on the chart's own mousedown listener
    // (ChartKL.tsx), not a keydown combo any handler matches through
    // isShortcut() -- listed here anyway so it shows up in the "?" overlay
    // and Settings' Shortcuts section, the same "a working interaction that
    // isn't discoverable might as well not exist" reasoning DRAWING_SHORTCUTS
    // above already applies to real keydown-dispatched shortcuts.
    id: 'measureDrag',
    combos: [{ key: 'Alt' }],
    label: 'Alt + drag',
    description: 'Hold and drag on the chart for an instant price/%/bars/time readout',
    category: 'Chart',
  },
  ...TIMEFRAME_SHORTCUTS,
  ...PANEL_TOGGLE_SHORTCUTS,
  ...DRAWING_TOOL_SHORTCUTS,
  ...SESSION_SHORTCUTS,
  {
    id: 'openPalette',
    combos: [{ key: 'k', ctrlOrMeta: true }],
    label: 'Ctrl/Cmd+K',
    description: 'Open the command palette',
    category: 'Global',
  },
  {
    id: 'showShortcuts',
    combos: [{ key: '?' }],
    label: '?',
    description: 'Show this shortcuts overlay',
    category: 'Global',
  },
  {
    id: 'closeOverlay',
    combos: [{ key: 'Escape' }],
    label: 'Esc',
    description: 'Close the command palette, shortcuts overlay, or settings panel',
    category: 'Global',
  },
]

export function isShortcut(e: KeyboardEvent, id: string): boolean {
  const def = SHORTCUTS.find((s) => s.id === id)
  return !!def && def.combos.some((c) => matchesCombo(e, c))
}
