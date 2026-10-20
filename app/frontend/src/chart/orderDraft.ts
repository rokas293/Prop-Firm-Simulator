// G11b: the Place Order dialog keeps its draft. Esc, the close button and a click
// outside all leave the form's edits in memory, and reopening the dialog (for the
// same session and the same position tool) restores them; Discard and a
// successful Save clear it. In-memory on purpose: a draft is a working state, not
// a record, so a reload starts clean.
import type { OrderForm } from './orderTicket'

interface Draft {
  signature: string
  form: OrderForm
}

const drafts = new Map<string, Draft>()

// What the dialog was opened from: nothing (empty), or the tool's three levels.
export function draftSignature(tool: { side: string; entry: number; sl: number; tp: number } | null): string {
  return tool ? `${tool.side}:${tool.entry}:${tool.sl}:${tool.tp}` : 'empty'
}

export function loadDraft(key: string, signature: string): OrderForm | null {
  const d = drafts.get(key)
  return d && d.signature === signature ? d.form : null
}

export function saveDraft(key: string, signature: string, form: OrderForm): void {
  drafts.set(key, { signature, form })
}

export function clearDraft(key: string): void {
  drafts.delete(key)
}
