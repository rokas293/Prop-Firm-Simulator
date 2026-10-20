import { describe, expect, it } from 'vitest'
import { CANDLE_CONTRAST, MIN_UI_CONTRAST, contrastRatio, ensureContrast } from '../../state/contrast'
import { THEME_PRESETS, resolveBase } from '../../state/themeStore'

// G11b: the candles are drawn at 3:1 or better against the chart background in BOTH themes,
// whatever preset's colours are in use (the stock green and red are 2.4:1 / 3.2:1 on light).
describe('candle colours clear the chart background in both themes', () => {
  for (const mode of ['dark', 'light'] as const) {
    const bg = resolveBase(mode).bg
    for (const preset of THEME_PRESETS) {
      it(`${preset.name} candles on the ${mode} background`, () => {
        const up = ensureContrast(preset.colors.upCandle, bg, CANDLE_CONTRAST)
        const down = ensureContrast(preset.colors.downCandle, bg, CANDLE_CONTRAST)
        expect(contrastRatio(up, bg)).toBeGreaterThanOrEqual(MIN_UI_CONTRAST)
        expect(contrastRatio(down, bg)).toBeGreaterThanOrEqual(MIN_UI_CONTRAST)
      })
    }
  }

  it('leaves a colour that already clears it exactly as it is (dark theme is untouched)', () => {
    const bg = resolveBase('dark').bg
    expect(ensureContrast('#3fb950', bg, CANDLE_CONTRAST)).toBe('#3fb950')
    expect(ensureContrast('#f85149', bg, CANDLE_CONTRAST)).toBe('#f85149')
  })
})
