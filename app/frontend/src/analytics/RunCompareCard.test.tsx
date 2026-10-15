// A signed number's colour must actually render: `text-text` and a tone class on one element
// race in the built stylesheet (text-text wins), so a toned cell must not carry text-text.
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it } from 'vitest'
import { Metric } from './RunCompareCard'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

describe('Metric', () => {
  it('a toned cell carries only its tone, an untoned one the text colour', () => {
    const host = document.createElement('table')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() =>
      root.render(
        <tbody>
          <Metric label="Net P&L" cells={['-$18.00', '$8.00', '$0.00']} tones={['text-negative-fg', 'text-positive-fg', '']} />
        </tbody>,
      ),
    )
    const cells = [...host.querySelectorAll('td')]
    expect(cells[0].className).toContain('text-negative-fg')
    expect(cells[0].className).not.toContain('text-text')
    expect(cells[1].className).toContain('text-positive-fg')
    expect(cells[2].className).toContain('text-text')
    act(() => root.unmount())
    host.remove()
  })
})
