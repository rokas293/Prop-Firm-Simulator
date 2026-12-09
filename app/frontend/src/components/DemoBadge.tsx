import { useHealth } from '../api/hooks'

// Shown only when the backend says the mounted data is the synthetic demo market (a marker file in its data
// directory, reported as `demo` by /api/health). The frontend renders the flag; it never decides it. Neutral chip:
// the badge is information, not an alert, so it carries no accent or semantic colour (DESIGN_LANGUAGE.md section 2).
const EXPLANATION = 'This stack runs on generated, deterministic data, not real market prices. Nothing here says anything about a real market.'

export function DemoBadgeView({ demo }: { demo: boolean | undefined }) {
  if (demo !== true) return null
  return (
    <span
      title={EXPLANATION}
      className="inline-flex h-6 shrink-0 items-center whitespace-nowrap rounded border border-border px-2 text-xs text-text-muted"
    >
      {/* Never hidden (it is an honesty marker), only shortened on narrow bars. */}
      <span aria-hidden className="md:hidden">Demo</span>
      <span aria-hidden className="hidden md:inline">Synthetic demo data</span>
      <span className="sr-only">Synthetic demo data. {EXPLANATION}</span>
    </span>
  )
}

export default function DemoBadge() {
  const { data } = useHealth()
  return <DemoBadgeView demo={data?.demo} />
}
