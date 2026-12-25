import EmptyState from '../components/EmptyState'
import { fmtEtLongDate } from '../timeFormat'

// A session whose replay window holds no bars at all (a start date in a gap of the
// data; new sessions are refused one). Without this it opened as a blank chart.
export default function NoBarsState({ startTime, onBack }: { startTime: number; onBack: () => void }) {
  return (
    <EmptyState
      title={`No bars around this session's start (${fmtEtLongDate(startTime)})`}
      hint="The data has a gap there, so there is nothing to replay. Create a new session with another start date."
    >
      <button type="button" onClick={onBack} className="h-7 rounded bg-surface-2 px-3 text-xs text-text hover:bg-surface-2-hover active:bg-surface-2-hover active:text-accent-fg focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-fg">
        Back to sessions
      </button>
    </EmptyState>
  )
}
