// R1: shown wherever results of different engine conventions would otherwise sit side by side.
export default function ConventionNotice({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p role="note" className="rounded border border-border bg-surface px-3 py-2 text-xs text-text-muted">
      <span className="text-warning">Engine conventions differ. </span>
      {message}
    </p>
  )
}
