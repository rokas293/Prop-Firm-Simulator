// Keyboard behaviour shared by every dropdown menu (G11c, WAI-ARIA menu-button pattern):
// opening moves focus into the menu, Arrow keys / Home / End move between rows (wrapping),
// typing a letter jumps to the next row starting with it, Escape closes and returns focus
// to the trigger, Tab closes. ContextMenu keeps its own document-level handler (its focus
// starts inside the menu and it has no trigger); this is for menus anchored to a button.
import { useCallback, useEffect, type KeyboardEvent, type RefObject } from 'react'

// menuitem, menuitemcheckbox, menuitemradio, and the listbox variant (option).
export const MENU_ITEM_SELECTOR =
  '[role="menuitem"],[role="menuitemcheckbox"],[role="menuitemradio"],[role="option"]'

export function enabledItems(menu: HTMLElement): HTMLElement[] {
  return Array.from(menu.querySelectorAll<HTMLElement>(MENU_ITEM_SELECTOR)).filter(
    (el) => !(el as HTMLButtonElement).disabled && el.getAttribute('aria-disabled') !== 'true',
  )
}

const TYPEAHEAD_RESET_MS = 600

export type MenuKeyAction = 'next' | 'prev' | 'first' | 'last' | 'typeahead' | null

// Pure: which row the key moves to. `current` is the focused index (-1 = none).
export function menuTarget(
  key: string,
  count: number,
  current: number,
  labels: string[],
  typed: string,
): { index: number; action: MenuKeyAction } | null {
  if (count === 0) return null
  switch (key) {
    case 'ArrowDown':
      return { index: (current + 1) % count, action: 'next' }
    case 'ArrowUp':
      return { index: (current - 1 + count) % count, action: 'prev' }
    case 'Home':
      return { index: 0, action: 'first' }
    case 'End':
      return { index: count - 1, action: 'last' }
  }
  if (key.length !== 1 || key === ' ' || typed === '') return null
  const needle = typed.toLowerCase()
  // A repeated single letter cycles through the rows that start with it.
  const cycling = needle.length > 1 && [...needle].every((c) => c === needle[0])
  const search = cycling ? needle[0] : needle
  const start = search.length === 1 ? current + 1 : current
  for (let i = 0; i < count; i++) {
    const idx = (start + i + count) % count
    if (labels[idx].toLowerCase().startsWith(search)) return { index: idx, action: 'typeahead' }
  }
  return null
}

const typed = { text: '', at: 0 }

// The key handler for a menu element, usable without the hook (the drawing toolbar's flyouts
// keep their open state in the parent). Handled keys are stopped so the workspace's single-key
// hotkeys (n, p, s, ...) and arrow-key trade navigation never fire from a focused row.
export function menuKeyDown(e: KeyboardEvent<HTMLElement>, close: (restoreFocus: boolean) => void) {
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (e.key === 'Escape') {
    e.preventDefault()
    e.stopPropagation()
    close(true)
    return
  }
  if (e.key === 'Tab') {
    close(false)
    return
  }
  const items = enabledItems(e.currentTarget)
  const current = items.indexOf(document.activeElement as HTMLElement)
  const isChar = e.key.length === 1 && e.key !== ' '
  if (isChar) {
    const now = Date.now()
    typed.text = now - typed.at > TYPEAHEAD_RESET_MS ? e.key : typed.text + e.key
    typed.at = now
  }
  const hit = menuTarget(
    e.key,
    items.length,
    current,
    items.map((el) => (el.textContent ?? '').trim()),
    typed.text,
  )
  if (hit) {
    e.preventDefault()
    e.stopPropagation()
    items[hit.index].focus()
  } else if (isChar) {
    e.stopPropagation()
  }
}

// Stable ref callback: focuses the first row when a menu mounts.
export function focusFirstItem(el: HTMLElement | null) {
  if (el) enabledItems(el)[0]?.focus()
}

export function useMenuKeys(
  open: boolean,
  setOpen: (open: boolean) => void,
  wrapRef: RefObject<HTMLElement | null>,
) {
  // Outside click closes; Escape closes and puts focus back on the trigger.
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false)
    }
    window.addEventListener('mousedown', onDown)
    return () => window.removeEventListener('mousedown', onDown)
  }, [open, setOpen, wrapRef])

  // Focus the checked row (else the first) when the menu opens.
  useEffect(() => {
    if (!open) return
    const menu = wrapRef.current?.querySelector<HTMLElement>('[role="menu"],[role="listbox"]')
    if (!menu) return
    const items = enabledItems(menu)
    const checked = items.find((el) => el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true')
    ;(checked ?? items[0])?.focus()
    // Closing by picking a row removes the focused element: put focus back on the trigger
    // rather than dropping it on the page. (A click elsewhere moves focus on afterwards.)
    const wrap = wrapRef.current
    return () => {
      if (document.activeElement === document.body || document.activeElement === null) {
        wrap?.querySelector<HTMLElement>('[aria-haspopup]')?.focus()
      }
    }
  }, [open, wrapRef])

  const onKeyDown = useCallback(
    (e: KeyboardEvent<HTMLElement>) => {
      menuKeyDown(e, (restoreFocus) => {
        setOpen(false)
        if (restoreFocus) wrapRef.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus()
      })
    },
    [setOpen, wrapRef],
  )

  return { onKeyDown }
}
