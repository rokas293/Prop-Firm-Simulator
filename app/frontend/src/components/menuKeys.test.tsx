import { act, useRef, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { menuPosition } from './ContextMenu'
import { menuTarget, useMenuKeys } from './menuKeys'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

describe('menuTarget', () => {
  const labels = ['Follow latest bar', 'Set replay start', 'Smooth candles', 'App settings']
  it('moves with the arrows, wrapping at both ends', () => {
    expect(menuTarget('ArrowDown', 4, 0, labels, '')?.index).toBe(1)
    expect(menuTarget('ArrowDown', 4, 3, labels, '')?.index).toBe(0)
    expect(menuTarget('ArrowUp', 4, 0, labels, '')?.index).toBe(3)
    expect(menuTarget('ArrowDown', 4, -1, labels, '')?.index).toBe(0)
  })
  it('Home and End jump to the ends', () => {
    expect(menuTarget('Home', 4, 2, labels, '')?.index).toBe(0)
    expect(menuTarget('End', 4, 1, labels, '')?.index).toBe(3)
  })
  it('typeahead goes to the next row starting with the letters, and a repeated letter cycles', () => {
    expect(menuTarget('s', 4, 0, labels, 's')?.index).toBe(1)
    expect(menuTarget('s', 4, 1, labels, 's')?.index).toBe(2)
    // "ss" cycles on from "Smooth candles" back round to "Set replay start".
    expect(menuTarget('s', 4, 2, labels, 'ss')?.index).toBe(1)
    expect(menuTarget('m', 4, 1, labels, 'sm')?.index).toBe(2)
    expect(menuTarget('z', 4, 0, labels, 'z')).toBeNull()
  })
  it('does nothing for an empty menu or a non-navigation key', () => {
    expect(menuTarget('ArrowDown', 0, -1, [], '')).toBeNull()
    expect(menuTarget('Enter', 4, 0, labels, '')).toBeNull()
  })
})

describe('menuPosition', () => {
  const vp = { width: 1000, height: 800 }
  const size = { width: 200, height: 100 }
  it('opens at the click when that covers nothing', () => {
    expect(menuPosition(size, { x: 100, y: 100 }, [], vp)).toEqual({ x: 100, y: 100 })
  })
  it('clamps into the viewport', () => {
    expect(menuPosition(size, { x: 990, y: 790 }, [], vp)).toEqual({ x: 792, y: 692 })
  })
  it('opens beside a label it would cover, not over it', () => {
    const label = { left: 700, top: 390, right: 900, bottom: 410 }
    const pos = menuPosition(size, { x: 850, y: 400 }, [label], vp)
    const box = { left: pos.x, top: pos.y, right: pos.x + size.width, bottom: pos.y + size.height }
    expect(box.right <= label.left || box.left >= label.right || box.bottom <= label.top || box.top >= label.bottom).toBe(true)
  })
})

let root: Root | null = null
afterEach(() => {
  act(() => root?.unmount())
  root = null
  document.body.innerHTML = ''
})

function Menu({ onPick }: { onPick: () => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const { onKeyDown } = useMenuKeys(open, setOpen, ref)
  return (
    <div ref={ref}>
      <button aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        Open
      </button>
      {open && (
        <div role="menu" onKeyDown={onKeyDown}>
          <button role="menuitemcheckbox" aria-checked="false" onClick={() => { onPick(); setOpen(false) }}>
            Alpha
          </button>
          <button role="menuitem" disabled>
            Beta
          </button>
          <button role="menuitem">Gamma</button>
        </div>
      )}
    </div>
  )
}

function key(target: Element, k: string) {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
  act(() => {
    target.dispatchEvent(e)
  })
  return e
}

describe('useMenuKeys', () => {
  function mountMenu() {
    const host = document.body.appendChild(document.createElement('div'))
    root = createRoot(host)
    const onPick = vi.fn()
    act(() => root!.render(<Menu onPick={onPick} />))
    const trigger = host.querySelector('button[aria-haspopup]') as HTMLButtonElement
    act(() => trigger.click())
    return { host, trigger, onPick }
  }

  it('focuses the first row on open and arrows skip disabled rows', () => {
    const { host } = mountMenu()
    const items = () => Array.from(host.querySelectorAll('[role^="menuitem"]')) as HTMLElement[]
    expect(document.activeElement).toBe(items()[0])
    key(document.activeElement!, 'ArrowDown')
    expect(document.activeElement).toBe(items()[2])
    key(document.activeElement!, 'ArrowDown')
    expect(document.activeElement).toBe(items()[0])
    key(document.activeElement!, 'End')
    expect(document.activeElement).toBe(items()[2])
  })

  it('stops the keys it handles, so the workspace hotkeys never see them', () => {
    mountMenu()
    expect(key(document.activeElement!, 'ArrowDown').defaultPrevented).toBe(true)
  })

  it('Escape closes and returns focus to the trigger', () => {
    const { host, trigger } = mountMenu()
    key(document.activeElement!, 'Escape')
    expect(host.querySelector('[role="menu"]')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('picking a row closes the menu and focus returns to the trigger', () => {
    const { host, trigger, onPick } = mountMenu()
    act(() => (document.activeElement as HTMLElement).click())
    expect(onPick).toHaveBeenCalledTimes(1)
    expect(host.querySelector('[role="menu"]')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })
})
