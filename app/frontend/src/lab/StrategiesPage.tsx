// Page 2 of the Eval Lab UI (#39): every idea and where it stands in the funnel. Not built yet.
import EmptyState from '../components/EmptyState'
import LabShell from './LabShell'

export default function StrategiesPage() {
  return (
    <LabShell page="strategies" title="Strategies">
      <EmptyState title="Strategies" hint="Every idea with its funnel stage, key numbers and kill reason arrives in the next step." />
    </LabShell>
  )
}
