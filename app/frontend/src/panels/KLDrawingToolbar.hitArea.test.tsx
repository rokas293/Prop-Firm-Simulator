import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it } from 'vitest'
import KLDrawingToolbar from './KLDrawingToolbar'

// The test DOM has no layout, so the chevron's hit box is worked out from its Tailwind
// spacing classes (1 step = 4 px) inside the 32 px tool button.
const px = (cls: string, utility: string) => {
  const m = cls.match(new RegExp(`(?:^| )${utility}-(\\d+)(?= |$)`))
  if (!m) throw new Error(`no ${utility} class in "${cls}"`)
  return Number(m[1]) * 4
}

describe('drawing tool buttons', () => {
  it("the group menu's hit area leaves the middle of the button to the tool", () => {
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
    const host = document.createElement('div')
    const root = createRoot(host)
    act(() => root.render(<KLDrawingToolbar klChartRef={{ current: null }} drawings={[]} armedTool={null} />))
    const chevrons = Array.from(host.querySelectorAll<HTMLButtonElement>('button[aria-label^="More "]'))
    expect(chevrons.length).toBe(4)
    for (const chevron of chevrons) {
      const cls = chevron.className
      const grow = px(cls, 'before:-left')
      const hitStart = 32 + px(cls, '-right') - px(cls, 'w') - grow
      expect(hitStart).toBeGreaterThan(16)
      expect(px(cls, 'before:-top')).toBe(grow)
    }
    act(() => root.unmount())
  })
})
