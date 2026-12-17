// Page 3 of the Eval Lab UI (#39): drop a TradingView export and read the reconciliation. Not built yet.
import EmptyState from '../components/EmptyState'
import LabShell from './LabShell'

export default function ImportPage() {
  return (
    <LabShell page="import" title="Import">
      <EmptyState title="Import" hint="Dropping a TradingView export and reading its reconciliation arrives in the last step." />
    </LabShell>
  )
}
