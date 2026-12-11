// Data versions (#47): which bars a number was computed on. 1 = each contract held until expiry,
// 2 = rolled by volume. A result that carries none was made on 1. The two differ around every roll,
// so views that put results side by side say so (never silently mix them).

export const DATA_VERSION_NAMES: Record<number, string> = {
  1: 'v1: each contract held until expiry',
  2: 'v2: rolled by volume',
}

// The short tag the headers carry: "data v2", or "data v1 + v2" for a scope that spans both.
export function dataVersionTag(versions: (number | null | undefined)[] | number | null | undefined): string {
  const list = Array.isArray(versions) ? versions : [versions]
  const d = [...new Set(list.map(dataVersionOf))].sort((a, b) => a - b)
  return `data ${d.map((v) => `v${v}`).join(' + ')}`
}

// Its hover text: the names of the versions in it.
export function dataVersionTitle(versions: (number | null | undefined)[] | number | null | undefined): string {
  const list = Array.isArray(versions) ? versions : [versions]
  const d = [...new Set(list.map(dataVersionOf))].sort((a, b) => a - b)
  return d.map((v) => DATA_VERSION_NAMES[v] ?? `v${v}`).join('; ')
}

export function dataVersionOf(v: number | null | undefined): number {
  return v ?? 1
}

// A sentence for a set of results shown together, or null when they share a data version.
export function mixedDataNotice(versions: (number | null | undefined)[], what: string): string | null {
  const d = [...new Set(versions.map(dataVersionOf))].sort((a, b) => a - b)
  if (d.length < 2) return null
  return `${what} mix data versions (${d.map((v) => DATA_VERSION_NAMES[v] ?? `v${v}`).join('; ')}). ` +
    'Numbers from around a contract roll are not comparable.'
}

// What a session's own workspace says about its bars. Nothing while it is on version 1 and version 1
// is current, so nothing changes until version 2 is switched on.
export function sessionDataNote(version: number | null | undefined, current: number | null | undefined): string | null {
  const v = dataVersionOf(version)
  const now = dataVersionOf(current)
  if (v === 2) {
    return 'This session replays data version 2: contracts roll by volume, and a position is closed for roll ' +
      'on the last bar before each switch.'
  }
  if (v >= now) return null
  return `This session replays data version ${v} (${DATA_VERSION_NAMES[v]}) and keeps it. ` +
    `New sessions use version ${now}, so their numbers around a roll will not match this one's.`
}
