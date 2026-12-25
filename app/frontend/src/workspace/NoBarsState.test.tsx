import { act, type ReactElement } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'
import NoBarsState from './NoBarsState'

function render(node: ReactElement) {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  const root = createRoot(host)
  act(() => root.render(node))
  return { host, unmount: () => act(() => root.unmount()) }
}

describe('a session with no bars', () => {
  it('says why and offers the way back', () => {
    const onBack = vi.fn()
    const { host, unmount } = render(<NoBarsState startTime={Date.UTC(2024, 2, 5, 14, 30) / 1000} onBack={onBack} />)
    expect(host.textContent).toContain("No bars around this session's start (5 Mar 2024)")
    act(() => host.querySelector('button')!.click())
    expect(onBack).toHaveBeenCalledOnce()
    unmount()
  })
})
