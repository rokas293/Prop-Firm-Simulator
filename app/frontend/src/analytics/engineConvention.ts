// R1: which account-judging convention produced a number. v1 = the account was observed at each bar's
// close and nothing flattened at 16:10; v2 = it is observed at each bar's worst point, a forced flatten
// fills at the worse of the close and the crossing price, and the Topstep preset is flat by 16:10.
// A result that carries no version was made before R1: v1. The numbers of the two are not comparable,
// so every view that puts results side by side says so (never silently mixes them).
export const CURRENT_ENGINE_CONVENTION = 2

export const CONVENTION_NAMES: Record<number, string> = {
  1: 'v1: judged at bar closes, no 16:10 holding rule',
  2: 'v2: judged at each bar\'s worst point, flat by 16:10',
}

export function conventionOf(v: number | null | undefined): number {
  return v ?? 1
}

export function distinctConventions(versions: (number | null | undefined)[]): number[] {
  return [...new Set(versions.map(conventionOf))].sort((a, b) => a - b)
}

export function conventionLabel(v: number | null | undefined): string {
  return CONVENTION_NAMES[conventionOf(v)] ?? `v${conventionOf(v)}`
}

// A sentence for a set of results shown together, or null when they all share a convention.
export function mixedConventionNotice(versions: (number | null | undefined)[], what: string): string | null {
  const d = distinctConventions(versions)
  if (d.length < 2) return null
  return `${what} mix engine conventions (${d.map((v) => CONVENTION_NAMES[v] ?? `v${v}`).join('; ')}). ` +
    'Their numbers are not comparable: re-run the older ones to compare like with like.'
}

// A result stored under one convention, read next to the engine as it runs now.
export function staleConventionNotice(version: number | null | undefined, what: string, against = CURRENT_ENGINE_CONVENTION): string | null {
  const v = conventionOf(version)
  if (v === against) return null
  return `${what} was made under engine convention ${v} (${CONVENTION_NAMES[v] ?? `v${v}`}); ` +
    `new runs use ${against}, so fresh numbers will not match these.`
}

// A session keeps the convention it was created under (its journal is a fact of those rules), so an
// older session says so in its own workspace. null for a session on the current convention.
export function sessionConventionNote(version: number | null | undefined): string | null {
  const v = conventionOf(version)
  if (v >= CURRENT_ENGINE_CONVENTION) return null
  return `This session was created under engine convention ${v} (${CONVENTION_NAMES[v] ?? `v${v}`}) and keeps those rules: ` +
    'no 16:10 ET flatten and no daily-lock flatten for manual trades. New sessions use convention ' +
    `${CURRENT_ENGINE_CONVENTION}, so their numbers will not match this one's.`
}
