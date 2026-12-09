// The demo badge renders the backend's `demo` flag and nothing else: absent for false, missing, or a failed fetch.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DemoBadgeView } from './DemoBadge'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('DemoBadgeView', () => {
  it('says "Synthetic demo data" when demo is true', () => {
    act(() => root.render(<DemoBadgeView demo={true} />))
    expect(host.textContent).toContain('Synthetic demo data')
    expect(host.textContent).toContain('not real market prices')
    expect(host.firstElementChild?.getAttribute('title')).toContain('not real market prices')
  })

  it.each([false, undefined])('renders nothing when demo is %s', (demo) => {
    act(() => root.render(<DemoBadgeView demo={demo} />))
    expect(host.innerHTML).toBe('')
  })
})
