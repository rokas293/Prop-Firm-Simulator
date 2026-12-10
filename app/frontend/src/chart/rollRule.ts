// Data version 2 (#47): the continuous series switches contract at known instants, and the two
// contracts trade at different prices, so nothing is carried across a switch. A position is closed
// at the close of the last bar on the old contract ("closed for roll") and working orders are
// cancelled. This is the browser twin of the engine's rule (propbt/engine/stepper.py); the server
// sends the switch instants with the session and cross-checks every save
// (bt_session_service._check_roll). A data version 1 session has none.
//
// Pure and framework-free, like holdingRestrictions.ts.

export interface RollSwitch {
  // Flat by this instant (unix seconds): the end of the last session on the old contract.
  close_time: number
  // The first instant of the new contract.
  open_time: number
  from_contract: string
  to_contract: string
}

// The first switch whose new contract has not opened at `time` (the list is in time order).
export function nextSwitchAfter(switches: readonly RollSwitch[], time: number): RollSwitch | null {
  return switches.find((s) => s.open_time > time) ?? null
}

export const ROLL_EXIT_TYPE = 'closed_for_roll'

// How an exit type reads in tables and tooltips: the others are shown as stored.
export function exitTypeLabel(exitType: string): string {
  return exitType === ROLL_EXIT_TYPE ? 'closed for roll' : exitType
}

export function closedForRollNotice(symbols: readonly string[]): string {
  return `${symbols.join(' and ')}: closed for roll. The series moves to the next contract here, ` +
    'so the position was closed on the last bar of the old one and working orders were cancelled.'
}
