// The Import page's words. The API's refusal messages carry the numbers; this turns each into a title, a plain
// sentence with those numbers, and what to do next. An unknown message is shown as it is, never swallowed.

export interface RefusalWords {
  title: string
  detail: string
  next: string
}

export const FILL_WORDS: Record<string, string> = { auto: 'Auto', bar: 'Bar open/close', level: 'Price levels' }

const SETTINGS_HINT = 'A wrong chart timezone, bar length or symbol is the usual cause.'

type Rule = [RegExp, (m: RegExpMatchArray) => RefusalWords]

const sentence = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}.`

const RULES: Rule[] = [
  [/^not reconciled \((bar|level) fills, requested \w+\): (no trade|\d+%) within ([\d.]+) points \(needs (\d+%)\), total differs by ([+-][\d.]+) points/,
    ([, mode, share, points, needed, difference]) => ({
      title: 'The trades do not match our bars',
      detail: `${share === 'no trade' ? 'No trade is' : `Only ${share} of trades are`} within ${Number(points)} points of TradingView's (at least ${needed} must be), and the total differs by ${fmtPoints(Number(difference), true)} points.`,
      next: `${SETTINGS_HINT} Fills were read as “${FILL_WORDS[mode]}”; if your strategy fills differently, choose the other fill mode.`,
    })],
  [/^too many unmatched trades \(\w+ fills, requested \w+\): (.+)$/,
    ([, over]) => ({
      title: 'Too many trades could not be placed on our bars',
      detail: over.split('; ').map(sentence).join(' '),
      next: `${SETTINGS_HINT} Each unplaced trade is listed below with the reason.`,
    })],
  [/^(\d+) trade\(s\) have no bar in our data at their time, first: trade (\d+)/,
    ([, count, first]) => ({
      title: 'Some trades are at times we have no bars for',
      detail: `Trades with no bar of ours at their time: ${count}. The first is trade ${first}.`,
      next: 'Check the chart timezone and bar length, and that the export stays inside the dates of our data.',
    })],
  [/^(\d+) trade\(s\) reach the in-sample cut \((\d{4}-\d{2}-\d{2})[^)]*\), first: trade (\d+)/,
    ([, count, cut, first]) => ({
      title: 'The list reaches past the in-sample period',
      detail: `Trades on or after ${cut}, which is held back for out-of-sample testing: ${count}. The first is trade ${first}.`,
      next: `In TradingView, end the test range before ${cut} and export again.`,
    })],
  [/^trades (\d+) and (\d+) overlap/,
    ([, a, b]) => ({
      title: 'Two trades overlap',
      detail: `Trades ${a} and ${b} are open at the same time. The Eval Lab replays one position at a time.`,
      next: 'Turn off pyramiding in the strategy and export again.',
    })],
  [/^the file holds no closed trade/, () => ({
    title: 'No closed trades in this file',
    detail: 'The export lists no trade with both an entry and an exit.',
    next: 'Export the list of trades after the strategy has closed at least one.',
  })],
  [/has no sheet|could not be read as a TradingView export|^Error tokenizing|^No columns to parse/, () => ({
    title: 'This file cannot be read as a TradingView export',
    detail: 'It does not hold a list of trades in the form TradingView writes.',
    next: 'In the Strategy Tester, export the list of trades as XLSX or CSV and drop that file here.',
  })],
  [/has no '([^']+)' column|^'(Trade number|Type|Date and time|Signal)'$/,
    ([, money, plain]) => ({
      title: 'A column is missing',
      detail: `The file has no “${money ?? plain}” column.`,
      next: 'Export the list of trades from the Strategy Tester without editing the file.',
    })],
  [/^data version (\d+) is not built/, ([, version]) => ({
    title: `Data version ${version} is not on this server`,
    detail: `There are no version ${version} bars to check the file against.`,
    next: 'Choose the other data version.',
  })],
  [/^unknown timezone '(.*)'/, ([, zone]) => ({
    title: 'Unknown timezone',
    detail: `“${zone}” is not a timezone name.`,
    next: 'Use a name like America/New_York or Europe/London, or pick one of the presets.',
  })],
  [/must end in \.xlsx or \.csv/, () => ({
    title: 'Not an XLSX or CSV file',
    detail: 'Only XLSX and CSV exports can be imported.',
    next: '',
  })],
  [/is over 10 MB/, () => ({ title: 'The file is too large', detail: 'The limit is 10 MB.', next: 'Export a shorter date range.' })],
  [/request body is empty/, () => ({ title: 'The file is empty', detail: 'There is nothing in it to import.', next: '' })],
  [/is unmatched and has no bar of ours/, () => ({
    title: 'A trade falls outside our data',
    detail: 'One trade has no bar of ours at or after its time, so it cannot be placed at all.',
    next: 'Check the chart timezone, and end the TradingView test range inside the dates of our data.',
  })],
  [/not backed by the bars/, (m) => ({
    title: 'The importer failed its own check',
    detail: `This is a fault in the importer, not in your file. ${m.input ?? ''}`,
    next: 'Keep the file and report this message.',
  })],
]

export function refusalWords(message: string): RefusalWords {
  for (const [pattern, words] of RULES) {
    const found = message.match(pattern)
    if (found) return words(found)
  }
  return { title: 'The import was refused', detail: message, next: '' }
}

export function fmtPoints(value: number, signed = false): string {
  const digits = Math.abs(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const zero = Math.round(Math.abs(value) * 100) === 0
  const sign = zero ? '' : value < 0 ? '−' : signed ? '+' : ''
  return `${sign}${digits}`
}
