// R1: shown wherever results of different engine conventions (or, #47, data versions) would
// otherwise sit side by side.
export default function ConventionNotice({ message, title = 'Engine conventions differ. ' }: { message: string | null; title?: string }) {
  if (!message) return null
  return (
    <p role="note" className="rounded border border-border bg-surface px-3 py-2 text-xs text-text-muted">
      <span className="text-warning">{title}</span>
      {message}
    </p>
  )
}
