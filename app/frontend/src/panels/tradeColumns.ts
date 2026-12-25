// The trade list's columns. Width lives with the column definition so the header
// row and every virtualized body row derive their grid from the same source
// (POLISH_ROADMAP Phase P4). `numeric` drives the header's alignment and which
// cells get the tabular/right-aligned treatment (DESIGN_AUDIT.md T1/T2).

export type SortColumn =
  | 'entry_time'
  | 'leg'
  | 'session'
  | 'side'
  | 'size_contracts'
  | 'entry_price'
  | 'exit_price'
  | 'exit_type'
  | 'pnl_usd'
  | 'r_multiple'
  | 'mae_points'
  | 'mfe_points'
  | 'setup_name'
  | 'grade'
  | 'tags'

export interface TradeColumn {
  key: SortColumn
  label: string
  width: number
  numeric?: boolean
}

// When, which way, what it made: these four lead so they stay on screen in the
// narrowest layout the panel ships with (340 px, "Chart-focused"); the rest
// scrolls sideways.
export const LEAD_COLUMNS: TradeColumn[] = [
  { key: 'entry_time', label: 'Entry time', width: 142 },
  { key: 'side', label: 'Side', width: 48 },
  { key: 'pnl_usd', label: 'PnL', width: 84, numeric: true },
  { key: 'r_multiple', label: 'R', width: 52, numeric: true },
]

const DETAIL_COLUMNS: TradeColumn[] = [
  { key: 'session', label: 'Session', width: 90 },
  { key: 'size_contracts', label: 'Size', width: 56, numeric: true },
  { key: 'entry_price', label: 'Entry', width: 84, numeric: true },
  { key: 'exit_price', label: 'Exit', width: 84, numeric: true },
  { key: 'exit_type', label: 'Exit type', width: 84 },
  { key: 'mae_points', label: 'MAE', width: 64, numeric: true },
  { key: 'mfe_points', label: 'MFE', width: 64, numeric: true },
]

export const COLUMNS: TradeColumn[] = [...LEAD_COLUMNS, { key: 'leg', label: 'Leg', width: 110 }, ...DETAIL_COLUMNS]

// FXR_SPEC.md phase F6: a manual run's trades have no strategy "leg", so that
// column is the journal's setup name, and grade + tags are added.
export const MANUAL_COLUMNS: TradeColumn[] = [
  ...LEAD_COLUMNS,
  { key: 'setup_name', label: 'Setup', width: 128 },
  ...DETAIL_COLUMNS,
  { key: 'grade', label: 'Grade', width: 56 },
  { key: 'tags', label: 'Tags', width: 160 },
]
