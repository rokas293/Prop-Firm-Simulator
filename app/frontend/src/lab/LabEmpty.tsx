// Before the first result: what the strategy's rules are and what a run will put on this canvas. The words about the
// strategy are the idea registry's (propbt/config/ideas.yaml).
import type { EvalLabIdea } from '../api/types'
import Skeleton from '../components/Skeleton'
import { CodeTag, Section } from './ui'

const PRODUCES: [string, string][] = [
  ['Verdict', 'Whether any config beats random entries at the same sizing by more than chance would.'],
  ['Pass rate', 'The share of attempts that pass the Topstep $50K Combine, next to random entries.'],
  ['Gap to random entries', 'The pass-rate gap to random entries at every size and target you pick.'],
  ['Accounts until a pass', 'The chance of at least one pass within several accounts.'],
  ['Days to pass', 'How many trading days the passed attempts took.'],
  ['One attempt, day by day', 'A passed and a failed attempt replayed day by day against the loss limit.'],
]

export default function LabEmpty({ strategyName, code, symbol, dataVersion, idea }: {
  strategyName: string
  code?: string | null
  symbol: string
  dataVersion: number
  /** undefined while the registry loads, null for a strategy no idea claims */
  idea: EvalLabIdea | null | undefined
}) {
  return (
    <div className="flex flex-col gap-6" data-testid="lab-empty">
      <div className="max-w-[72ch]">
        <h2 className="text-[20px] font-medium leading-[1.1] text-text">Not evaluated yet</h2>
        <p className="mt-2 text-[13px] leading-[1.4] text-text">
          {strategyName} <CodeTag code={code} /> has no results on {symbol}, data v{dataVersion}. Set the sizes and targets in the ticket, then press Run evaluation.
        </p>
      </div>
      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Section title="Rules">
          {idea === undefined ? <Skeleton className="h-16" /> : (
            <div className="max-w-[72ch] text-[13px] leading-[1.4] text-text">
              <p>{idea ? idea.rules : 'No rules are logged for this strategy yet. Write them in EXPERIMENT_LOG.md first.'}</p>
              {idea?.kill_reason && <p className="mt-3 text-text-muted">Why it was killed: {idea.kill_reason}</p>}
            </div>
          )}
        </Section>
        <Section title="What a run produces">
          <dl className="flex flex-col gap-3">
            {PRODUCES.map(([name, what]) => (
              <div key={name}>
                <dt className="text-[13px] font-medium text-text">{name}</dt>
                <dd className="mt-1 text-xs leading-[1.4] text-text-muted">{what}</dd>
              </div>
            ))}
          </dl>
        </Section>
      </div>
    </div>
  )
}
