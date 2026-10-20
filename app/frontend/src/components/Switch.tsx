// The on/off switch shared across the app, all five states. ON is the accent
// (G11b: accent everywhere, so "on" reads the same in every popover). OFF is a
// solid muted track, not a translucent tint: it clears 3:1 against the surface it
// sits on in both themes (the knob is the page background colour on both
// tracks, so it always reads against the track). There is one look: no per-context
// variants.
export default function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean
  onChange: (v: boolean) => void
  label: string
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative h-5 w-9 flex-none rounded-full transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-fg disabled:cursor-not-allowed disabled:opacity-40 ${
        checked ? 'bg-accent-fg enabled:hover:opacity-90 enabled:active:opacity-80' : 'bg-text-muted enabled:hover:opacity-90 enabled:active:opacity-80'
      }`}
    >
      <span
        className={`absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-bg transition-transform duration-150 ${checked ? 'translate-x-4' : 'translate-x-0'}`}
        aria-hidden
      />
    </button>
  )
}
