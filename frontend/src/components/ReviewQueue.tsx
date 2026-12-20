import { useState } from 'react'
import type { AppConfig, Approval, Reviewer } from '../api'
import { ApiError, ago, api, eur } from '../api'
import { ReviewerAvatar } from './Avatar'

const QUICK_REASONS = [
  'Outside the 30-day window. Offer store credit instead.',
  'Ask the customer for a photo of the damage first.',
  'Already refunded by a colleague. Apologise for the confusion.',
]

interface Props {
  config: AppConfig
  reviewer: Reviewer
  onReviewer: (r: Reviewer) => void
  pending: Approval[]
  onDecided: (threadId: string) => void
  onOpenThread: (threadId: string) => void
}

export function ReviewQueue({ config, reviewer, onReviewer, pending, onDecided, onOpenThread }: Props) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 rounded-xl bg-stone-50 p-3 ring-1 ring-stone-200">
        <span className="text-sm text-stone-600">Reviewing as</span>
        <div className="flex flex-wrap gap-1.5">
          {config.reviewers.map((r) => (
            <button
              key={r.id}
              onClick={() => onReviewer(r)}
              className={`flex items-center gap-2 rounded-full py-1 pl-1 pr-3 text-sm ring-1 transition ${
                r.id === reviewer.id
                  ? 'bg-white font-medium text-stone-900 shadow-sm ring-brand-500'
                  : 'text-stone-600 ring-stone-200 hover:bg-white'
              }`}
            >
              <ReviewerAvatar name={r.name} size={24} />
              {r.name.split(' ')[0]}
              <span className="text-xs text-stone-500">
                {r.role} · {r.limit_eur == null ? 'no limit' : `≤ ${eur(r.limit_eur)}`}
              </span>
            </button>
          ))}
        </div>
      </div>

      {pending.length === 0 ? (
        <div className="rounded-xl border border-dashed border-stone-300 px-6 py-12 text-center">
          <p className="text-sm font-medium text-stone-700">Nothing to review</p>
          <p className="mt-1 text-sm text-stone-500">
            Refunds up to {eur(config.review_above_eur)} run automatically. Ask {config.assistant_name} for a larger
            one to see a request appear here.
          </p>
        </div>
      ) : (
        pending.map((a) => (
          <ApprovalCard key={a.id} approval={a} reviewer={reviewer} config={config} onDecided={onDecided} onOpenThread={onOpenThread} />
        ))
      )}
    </div>
  )
}

function ApprovalCard({
  approval,
  reviewer,
  config,
  onDecided,
  onOpenThread,
}: {
  approval: Approval
  reviewer: Reviewer
  config: AppConfig
  onDecided: (threadId: string) => void
  onOpenThread: (threadId: string) => void
}) {
  const proposed = Number(approval.proposed_args.amount_eur ?? 0)
  const [mode, setMode] = useState<'idle' | 'edit' | 'reject'>('idle')
  const [amount, setAmount] = useState(String(proposed))
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const limit = reviewer.limit_eur
  const overLimit = limit != null && proposed > limit
  const editAmount = Number(amount)
  const editOverLimit = limit != null && editAmount > limit
  const needs = config.reviewers.find((r) => r.limit_eur == null || r.limit_eur >= proposed)

  const send = async (decision: 'approve' | 'edit' | 'reject') => {
    setBusy(true)
    setError(null)
    try {
      await api.decide(approval.id, {
        reviewer_id: reviewer.id,
        decision,
        amount_eur: decision === 'edit' ? editAmount : undefined,
        message: decision === 'reject' ? reason : undefined,
      })
      onDecided(approval.thread_id)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const details = approval.description
    .split('\n')
    .slice(1)
    .filter((l) => !l.startsWith("Agent's reason:"))

  return (
    <article className="overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-stone-200">
      <div className="flex items-start gap-4 border-b border-stone-100 p-4">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-amber-100 text-xl">💶</div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h3 className="text-base font-semibold text-stone-900">
              Refund {eur(proposed)} <span className="font-normal text-stone-500">on</span>{' '}
              {approval.proposed_args.order_id}
            </h3>
            <span className="text-xs text-stone-500">requested {ago(approval.created_at)}</span>
          </div>
          <p className="mt-1 text-sm text-stone-700">
            <span className="text-stone-500">Agent's reason:</span>{' '}
            {approval.proposed_args.reason || <em>none given</em>}
          </p>
        </div>
        <button
          onClick={() => onOpenThread(approval.thread_id)}
          className="shrink-0 rounded-lg px-2 py-1 text-xs text-brand-700 hover:bg-brand-50"
        >
          View chat →
        </button>
      </div>

      <div className="bg-stone-50 px-4 py-3 text-sm text-stone-700">
        {details.map((d, i) => (
          <p key={i} className="leading-relaxed">
            {d}
          </p>
        ))}
      </div>

      <div className="space-y-3 p-4">
        {overLimit && (
          <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
            {reviewer.name} can approve up to {eur(limit)}. Approving {eur(proposed)} needs{' '}
            <strong>{needs?.name ?? 'someone else'}</strong> ({needs?.role}). You can still lower the amount or
            reject it.
          </p>
        )}

        {mode === 'idle' && (
          <div className="flex flex-wrap gap-2">
            <button
              disabled={busy || overLimit}
              onClick={() => send('approve')}
              className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-40"
            >
              Approve {eur(proposed)}
            </button>
            <button
              disabled={busy}
              onClick={() => setMode('edit')}
              className="rounded-lg bg-white px-4 py-2 text-sm font-medium text-stone-800 ring-1 ring-stone-300 hover:bg-stone-50"
            >
              Change amount
            </button>
            <button
              disabled={busy}
              onClick={() => setMode('reject')}
              className="rounded-lg bg-white px-4 py-2 text-sm font-medium text-rose-700 ring-1 ring-rose-200 hover:bg-rose-50"
            >
              Reject
            </button>
          </div>
        )}

        {mode === 'edit' && (
          <div className="space-y-2">
            <label className="block text-sm font-medium text-stone-700">New refund amount (EUR)</label>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="number"
                min={0.01}
                step={0.01}
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="w-36 rounded-lg border border-stone-300 px-3 py-2 text-sm outline-none focus:border-brand-500"
              />
              {[0.5, 0.25].map((f) => (
                <button
                  key={f}
                  onClick={() => setAmount((proposed * f).toFixed(2))}
                  className="rounded-full bg-stone-100 px-3 py-1 text-xs text-stone-700 hover:bg-stone-200"
                >
                  {f * 100}%
                </button>
              ))}
              <button
                disabled={busy || !(editAmount > 0) || editOverLimit}
                onClick={() => send('edit')}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-700 disabled:opacity-40"
              >
                Refund {eur(editAmount || 0)} instead
              </button>
              <button onClick={() => setMode('idle')} className="px-2 text-sm text-stone-500 hover:text-stone-800">
                Cancel
              </button>
            </div>
            {editOverLimit && <p className="text-xs text-amber-700">Above your limit of {eur(limit)}.</p>}
          </div>
        )}

        {mode === 'reject' && (
          <div className="space-y-2">
            <label className="block text-sm font-medium text-stone-700">
              Reason for {config.assistant_name}{' '}
              <span className="font-normal text-stone-500">(she reads it and uses it to answer the customer)</span>
            </label>
            <div className="flex flex-wrap gap-1.5">
              {QUICK_REASONS.map((r) => (
                <button
                  key={r}
                  onClick={() => setReason(r)}
                  className="rounded-full bg-stone-100 px-3 py-1 text-xs text-stone-700 hover:bg-stone-200"
                >
                  {r}
                </button>
              ))}
            </div>
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              rows={2}
              placeholder="e.g. Outside the 30-day window. Offer store credit."
              className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm outline-none focus:border-brand-500"
            />
            <div className="flex gap-2">
              <button
                disabled={busy || !reason.trim()}
                onClick={() => send('reject')}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-40"
              >
                Reject refund
              </button>
              <button onClick={() => setMode('idle')} className="px-2 text-sm text-stone-500 hover:text-stone-800">
                Cancel
              </button>
            </div>
          </div>
        )}

        {busy && <p className="text-xs text-stone-500">Sending decision… {config.assistant_name} is continuing the conversation.</p>}
        {error && <p className="rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</p>}
      </div>
    </article>
  )
}
