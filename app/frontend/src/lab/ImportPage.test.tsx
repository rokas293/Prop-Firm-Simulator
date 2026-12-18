// Refusals read as words with their numbers; an import is only deleted after a confirmation; a file imported before
// says so.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LabApiError } from '../api/client'
import type { EvalLabImport } from '../api/types'
import ImportPage from './ImportPage'
import { fmtPoints, refusalWords } from './importWords'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const IMPORT: EvalLabImport = {
  id: '0123456789ab', strategy: 'import_0123456789ab', name: 'list.xlsx', label: 'Imported · list.xlsx', symbol: 'MNQ',
  data_version: 2, bar_minutes: 5, chart_timezone: 'America/New_York', fill_mode: 'level', created_utc: '2026-12-01T10:00:00+00:00',
  tolerance: { max_trade_points: 5, min_share_within: 0.9, max_total_share: 0.1 }, n_results: 2, reused: false, differs: [],
  reconciliation: {
    trades: 200, share_within: 0.985, accepted: true, reversals_closed_early: 0, fill_mode_requested: 'auto', fill_mode_used: 'level',
    mode_evidence: { entries_at_bar_open: 0.12 }, matched_trades: 199, matched_share: 0.995, unmatched_note: 'Kept at TradingView prices.',
    unmatched: [{ trade_no: 7, day: '2023-03-01', reason: 'entry level never reached', roll_week: false, points: -12.5 }],
    unmatched_by_reason: { 'entry level never reached': 1 },
    totals_rows: [{ label: 'All trades', trades: 200, our_points: 1561.5, tradingview_points: 1500, difference_points: 61.5 }],
  },
}

const state = vi.hoisted(() => ({
  imports: [] as unknown[],
  upload: {} as Record<string, unknown>,
  remove: {} as Record<string, unknown>,
}))
vi.mock('../api/hooks', () => ({
  useEvalLabImports: () => ({ data: state.imports, isLoading: false, isError: false }),
  useImportEvalLabList: () => state.upload,
  useDeleteEvalLabImport: () => state.remove,
}))
vi.mock('../components/DemoBadge', () => ({ default: () => null }))

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  state.imports = [IMPORT]
  state.upload = { mutate: vi.fn(), reset: vi.fn(), isPending: false, isError: false }
  state.remove = { mutate: vi.fn(), reset: vi.fn(), isPending: false, isError: false }
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

const render = () => act(() => root.render(<ImportPage />))
const button = (name: string) => [...host.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)!
const click = (name: string) => act(() => button(name).click())

describe('refusalWords', () => {
  const cases: [string, string, string[]][] = [
    ['not reconciled (bar fills, requested auto): 62% within 5.0 points (needs 90%), total differs by +12.3 points',
      'The trades do not match our bars', ['Only 62%', 'within 5 points', 'at least 90%', '+12.30 points']],
    ['too many unmatched trades (level fills, requested auto): 12.0% of trades are unmatched (limit 5%); unmatched trades carry 20.0% of the absolute P&L (limit 10%)',
      'Too many trades could not be placed on our bars', ['12.0% of trades are unmatched (limit 5%).', 'Unmatched trades carry 20.0%']],
    ['3 trade(s) have no bar in our data at their time, first: trade 41', 'Some trades are at times we have no bars for', ['3', 'trade 41']],
    ['2 trade(s) reach the in-sample cut (2024-07-23 00:00:00+00:00), first: trade 812. Export the in-sample range only.',
      'The list reaches past the in-sample period', ['2024-07-23', 'trade 812']],
    ['trades 4 and 5 overlap: one position at a time is supported', 'Two trades overlap', ['Trades 4 and 5']],
    ['the file holds no closed trade', 'No closed trades in this file', []],
    ["upload.xlsx has no sheet 'Trades'; it has ['Sheet1']", 'This file cannot be read as a TradingView export', []],
    ["the trade list has no 'Price' column; it has ['a']", 'A column is missing', ['“Price”']],
    ["'Date and time'", 'A column is missing', ['“Date and time”']],
    ["unknown timezone 'Mars/Base'", 'Unknown timezone', ['Mars/Base']],
    ['data version 2 is not built: no C:/x/manifest.json', 'Data version 2 is not on this server', ['version 2 bars']],
  ]

  it.each(cases)('%s', (message, title, parts) => {
    const words = refusalWords(message)
    expect(words.title).toBe(title)
    for (const part of parts) expect(words.detail + words.next).toContain(part)
  })

  it('shows a message it does not know as it is', () => {
    expect(refusalWords('something new')).toEqual({ title: 'The import was refused', detail: 'something new', next: '' })
  })

  it('formats points with a real minus and no negative zero', () => {
    expect([fmtPoints(61.5, true), fmtPoints(-3, true), fmtPoints(-0.001, true)]).toEqual(['+61.50', '−3.00', '0.00'])
  })
})

describe('ImportPage', () => {
  it('shows a stored report with the difference and says why ours is higher', () => {
    render()
    click('Show the report for Imported · list.xlsx')
    for (const words of ['99.5%', '199 of 200 trades', 'Within 5 points', '+61.50', 'time exits', 'entry level never reached']) {
      expect(host.textContent).toContain(words)
    }
  })

  it('deletes only after the confirmation', () => {
    render()
    click('Delete Imported · list.xlsx')
    const dialog = host.querySelector('[role="alertdialog"]')!
    expect(dialog.textContent).toContain('its 2 saved results')
    expect(document.activeElement?.textContent).toBe('Cancel')
    expect(state.remove.mutate).not.toHaveBeenCalled()
    click('Cancel')
    expect(host.querySelector('[role="alertdialog"]')).toBeNull()
    click('Delete Imported · list.xlsx')
    act(() => [...host.querySelectorAll('[role="alertdialog"] button')].find((b) => b.textContent === 'Delete import')!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(state.remove.mutate).toHaveBeenCalledWith(IMPORT.id, expect.anything())
  })

  it('says when the file was already imported with other settings', () => {
    state.upload = {
      ...state.upload, data: { ...IMPORT, reused: true, differs: ['bar length'] },
      mutate: vi.fn(),
    }
    render()
    click('Show the report for Imported · list.xlsx')      // viewing from the list drops the upload's answer
    expect(state.upload.reset).toHaveBeenCalled()
    expect(host.textContent).toContain('already imported on 2026-12-01')
    expect(host.textContent).toContain('different bar length')
  })

  it('shows a refusal in words with its numbers', () => {
    state.upload = {
      ...state.upload, isError: true,
      error: new LabApiError(422, 'not reconciled (bar fills, requested bar): 40% within 5.0 points (needs 90%), total differs by -90.0 points'),
    }
    render()
    const alert = host.querySelector('[role="alert"]')!
    for (const words of ['The trades do not match our bars', 'Only 40%', '−90.00 points', 'Nothing was saved.']) {
      expect(alert.textContent).toContain(words)
    }
  })
})
