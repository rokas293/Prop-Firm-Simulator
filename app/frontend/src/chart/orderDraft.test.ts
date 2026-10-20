import { beforeEach, describe, expect, it } from 'vitest'
import { clearDraft, draftSignature, loadDraft, saveDraft } from './orderDraft'
import type { OrderForm } from './orderTicket'

const form = { contracts: '3' } as unknown as OrderForm

describe('order draft', () => {
  beforeEach(() => clearDraft('s1'))

  it('restores for the same session and the same origin', () => {
    saveDraft('s1', draftSignature(null), form)
    expect(loadDraft('s1', draftSignature(null))).toBe(form)
  })

  it('is not restored for another session or a moved position tool', () => {
    saveDraft('s1', draftSignature({ side: 'long', entry: 100, sl: 99, tp: 102 }), form)
    expect(loadDraft('s2', draftSignature({ side: 'long', entry: 100, sl: 99, tp: 102 }))).toBeNull()
    expect(loadDraft('s1', draftSignature({ side: 'long', entry: 100, sl: 98, tp: 102 }))).toBeNull()
  })

  it('clear drops it', () => {
    saveDraft('s1', 'empty', form)
    clearDraft('s1')
    expect(loadDraft('s1', 'empty')).toBeNull()
  })
})
