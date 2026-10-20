// The strategy's decisions on the KLineCharts engine (FXR_V2_SPEC.md section 8, G10b): one
// marker per decision above the candle it was decided on, and -- for the decision whose panel is
// open -- its levels as horizontal lines.
//
// The three kinds differ by SHAPE and weight, not by colour (DESIGN_LANGUAGE.md section 2: colour
// is for data; the trade triangles already carry long / short):
//   entry  filled disc          the strategy opened a position
//   exit   ring                 it closed (take profit, stop, a forced flatten)
//   skip   small dim disc       it looked and passed
// The selected decision gets the accent ring. Every marker is clickable (a larger invisible
// hit disc), and shows the engine's own label when there is room (chart/decisions.ts planLabels).
import { registerOverlay, type OverlayCreate, type OverlayFigure } from 'klinecharts'
import type { DecisionKind } from '../../api/types'
import { hexToRgba } from '../color'
import { FONT_FAMILY, FONT_SIZE, TEXT_RESET } from './orderLabelOverlay'

export const KL_DECISION_MARKER = 'klDecisionMarker'
export const KL_DECISION_LEVEL = 'klDecisionLevel'
export const DECISION_GROUP = 'kl-decision-marker'
export const DECISION_LEVEL_GROUP = 'kl-decision-level'

// Pixels (4px grid): the first marker sits this far above its candle's high; each further one on
// the same candle stacks above it.
const LIFT = 12
const STACK = 12
const HIT_RADIUS = 8
const RADIUS: Record<DecisionKind, number> = { entry: 4, exit: 4, skip: 2 }
const LABEL_GAP = 8
// Where a level's label starts: just right of the decision panel when it sits on the left, else
// at the pane's left edge (the panel is on the right).
const LEVEL_LABEL_X_PANEL_LEFT = 344
const LEVEL_LABEL_X_PANEL_RIGHT = 12

// How far above its candle's high the marker at stack position `stack` sits, in pixels.
export function decisionMarkerLift(stack: number): number {
  return LIFT + stack * STACK
}

export interface DecisionMarkerPalette {
  // The pane background, for the plate behind a label (text on candles is otherwise cut up).
  bg: string
  text: string
  textMuted: string
  accent: string
}

interface DecisionMarkerData {
  kind: DecisionKind
  selected: boolean
  text: string
  side: 'right' | 'left'
  stack: number
  palette: DecisionMarkerPalette
}

export interface DecisionLevelPalette {
  bg: string
  text: string
  textMuted: string
  warning: string
  positive: string
}

interface DecisionLevelData {
  text: string
  role: string
  palette: DecisionLevelPalette
  labelX: number
}

let registered = false
export function ensureDecisionOverlaysRegistered(): void {
  if (registered) return
  registered = true

  registerOverlay({
    name: KL_DECISION_MARKER,
    totalStep: 1,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, overlay }) => {
      const [p] = coordinates
      const data = overlay.extendData as DecisionMarkerData | undefined
      if (!p || !data) return []
      const y = p.y - decisionMarkerLift(data.stack)
      const { kind, palette } = data
      const r = RADIUS[kind]
      const ink = kind === 'skip' ? hexToRgba(palette.textMuted, 0.75) : palette.text
      const figures: OverlayFigure[] = [
        {
          type: 'circle',
          key: 'hit',
          attrs: { x: p.x, y, r: HIT_RADIUS },
          styles: { style: 'fill', color: 'transparent' },
        },
      ]
      if (data.selected) {
        figures.push({
          type: 'circle',
          key: 'selected',
          ignoreEvent: true,
          attrs: { x: p.x, y, r: r + 4 },
          styles: { style: 'stroke', borderColor: palette.accent, borderSize: 2 },
        })
      }
      figures.push(
        kind === 'exit'
          ? {
              type: 'circle',
              key: 'shape',
              ignoreEvent: true,
              attrs: { x: p.x, y, r },
              styles: { style: 'stroke', borderColor: ink, borderSize: 2 },
            }
          : {
              type: 'circle',
              key: 'shape',
              ignoreEvent: true,
              attrs: { x: p.x, y, r },
              styles: { style: 'fill', color: ink },
            },
      )
      if (data.text) {
        const right = data.side === 'right'
        figures.push({
          type: 'text',
          key: 'label',
          ignoreEvent: true,
          attrs: {
            x: p.x + (right ? 1 : -1) * (r + LABEL_GAP),
            y,
            text: data.text,
            align: right ? 'left' : 'right',
            baseline: 'middle',
          },
          styles: {
            ...TEXT_RESET,
            backgroundColor: hexToRgba(palette.bg, 0.8),
            paddingLeft: 3,
            paddingRight: 3,
            paddingTop: 1,
            paddingBottom: 1,
            color: data.selected || kind === 'entry' ? palette.text : palette.textMuted,
            size: FONT_SIZE,
            family: FONT_FAMILY,
          },
        })
      }
      return figures
    },
  })

  registerOverlay({
    name: KL_DECISION_LEVEL,
    totalStep: 1,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, bounding, overlay }) => {
      const [p] = coordinates
      const data = overlay.extendData as DecisionLevelData | undefined
      if (!p || !data) return []
      const pal = data.palette
      const color =
        data.role === 'sl' ? pal.warning : data.role === 'tp' ? pal.positive : data.role === 'bos' ? pal.text : pal.textMuted
      const dash = data.role === 'swing' ? [2, 4] : [6, 4]
      return [
        {
          type: 'line',
          ignoreEvent: true,
          attrs: { coordinates: [{ x: 0, y: p.y }, { x: bounding.width, y: p.y }] },
          styles: { style: 'dashed', color: hexToRgba(color, 0.8), size: 1, dashedValue: dash },
        },
        {
          type: 'text',
          ignoreEvent: true,
          // Just right of the decision panel (320px wide at 12px in): the right edge belongs to
          // the order labels, and under the panel nothing could be read.
          attrs: { x: data.labelX, y: p.y - 8, text: data.text, align: 'left', baseline: 'middle' },
          styles: {
            ...TEXT_RESET,
            backgroundColor: hexToRgba(pal.bg, 0.8),
            paddingLeft: 3,
            paddingRight: 3,
            paddingTop: 1,
            paddingBottom: 1,
            // The line carries the role colour; the words are neutral (a price is not signed).
            color: pal.text,
            size: FONT_SIZE,
            family: FONT_FAMILY,
          },
        },
      ]
    },
  })
}

export interface DecisionMarkerSpec {
  id: string
  kind: DecisionKind
  // The candle this decision sits on, in ms, and that candle's high (the marker rides above it).
  timestamp: number
  anchorPrice: number
  stack: number
  selected: boolean
  text: string
  side: 'right' | 'left'
}

export function buildDecisionMarkerOverlays(
  specs: readonly DecisionMarkerSpec[],
  palette: DecisionMarkerPalette,
  onClick: (id: string) => void,
): OverlayCreate[] {
  return specs.map((s) => ({
    id: `kl-decision-${s.id}`,
    name: KL_DECISION_MARKER,
    groupId: DECISION_GROUP,
    lock: true,
    zLevel: s.selected ? 2 : 1,
    points: [{ timestamp: s.timestamp, value: s.anchorPrice }],
    extendData: {
      kind: s.kind, selected: s.selected, text: s.text, side: s.side, stack: s.stack, palette,
    } satisfies DecisionMarkerData,
    onClick: () => {
      onClick(s.id)
      return true
    },
  }))
}

export interface DecisionLevelSpec {
  key: string
  role: string
  price: number
  text: string
}

export function buildDecisionLevelOverlays(
  levels: readonly DecisionLevelSpec[],
  timestamp: number,
  palette: DecisionLevelPalette,
  panelSide: 'left' | 'right' = 'left',
): OverlayCreate[] {
  return levels.map((l) => ({
    id: `kl-decision-level-${l.key}`,
    name: KL_DECISION_LEVEL,
    groupId: DECISION_LEVEL_GROUP,
    lock: true,
    points: [{ timestamp, value: l.price }],
    extendData: { text: l.text, role: l.role, palette, labelX: panelSide === 'left' ? LEVEL_LABEL_X_PANEL_LEFT : LEVEL_LABEL_X_PANEL_RIGHT } satisfies DecisionLevelData,
  }))
}
