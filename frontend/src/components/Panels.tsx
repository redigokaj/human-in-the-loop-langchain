import type { Approval, ApprovalStatus, Order, Refund, Stats } from '../api'
import { ago, duration, eur } from '../api'
import { ReviewerAvatar } from './Avatar'

const STATUS_STYLE: Record<ApprovalStatus, string> = {
  pending: 'bg-amber-100 text-amber-800',
  approved: 'bg-emerald-100 text-emerald-800',
  edited: 'bg-sky-100 text-sky-800',
  rejected: 'bg-rose-100 text-rose-800',
  expired: 'bg-stone-200 text-stone-700',
}

export function StatusPill({ status }: { status: string }) {
  const style = STATUS_STYLE[status as ApprovalStatus] ?? 'bg-stone-100 text-stone-700'
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${style}`}>{status}</span>
}

export function OrdersPanel({ orders, refunds }: { orders: Order[]; refunds: Refund[] }) {
  return (
    <div className="space-y-6">
      <section>
        <h3 className="mb-2 text-sm font-semibold text-stone-700">Orders</h3>
        <div className="overflow-x-auto rounded-xl ring-1 ring-stone-200">
          <table className="w-full text-left text-sm">
            <thead className="bg-stone-50 text-xs uppercase tracking-wide text-stone-500">
              <tr>
                <th className="px-3 py-2">Order</th>
                <th className="px-3 py-2">Customer</th>
                <th className="px-3 py-2">Item</th>
                <th className="px-3 py-2 text-right">Amount</th>
                <th className="px-3 py-2 text-right">Refunded</th>
                <th className="px-3 py-2">Bought</th>
                <th className="px-3 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-100 bg-white">
              {orders.map((o) => (
                <tr key={o.id}>
                  <td className="px-3 py-2 font-mono text-xs">{o.id}</td>
                  <td className="px-3 py-2">{o.customer_name}</td>
                  <td className="px-3 py-2 text-stone-600">{o.item}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{eur(o.amount_eur)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{o.refunded_eur ? eur(o.refunded_eur) : '—'}</td>
                  <td className="px-3 py-2 text-stone-500">{ago(o.purchased_at)}</td>
                  <td className="px-3 py-2">
                    <StatusPill status={o.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-stone-700">Refunds issued</h3>
        {refunds.length === 0 ? (
          <p className="rounded-xl border border-dashed border-stone-300 px-4 py-6 text-center text-sm text-stone-500">
            No money has moved yet.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl ring-1 ring-stone-200">
            <table className="w-full text-left text-sm">
              <thead className="bg-stone-50 text-xs uppercase tracking-wide text-stone-500">
                <tr>
                  <th className="px-3 py-2">When</th>
                  <th className="px-3 py-2">Order</th>
                  <th className="px-3 py-2 text-right">Amount</th>
                  <th className="px-3 py-2">How</th>
                  <th className="px-3 py-2">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100 bg-white">
                {refunds.map((r) => (
                  <tr key={r.id}>
                    <td className="px-3 py-2 text-stone-500">{ago(r.created_at)}</td>
                    <td className="px-3 py-2 font-mono text-xs">{r.order_id}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{eur(r.amount_eur)}</td>
                    <td className="px-3 py-2">
                      {r.reviewed ? (
                        <span className="text-xs">
                          <StatusPill status={r.approval_status ?? 'approved'} /> by {r.reviewer?.name}
                        </span>
                      ) : (
                        <span className="text-xs text-stone-500">Automatic (under limit)</span>
                      )}
                    </td>
                    <td className="max-w-xs truncate px-3 py-2 text-stone-600" title={r.reason}>
                      {r.reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

const pct = (n: number | null) => (n == null ? '—' : `${Math.round(n * 100)}%`)

export function MetricsPanel({
  stats,
  history,
  onExpire,
}: {
  stats: Stats | null
  history: Approval[]
  onExpire: () => void
}) {
  if (!stats) return null
  const tiles = [
    { label: 'Review requests', value: String(stats.total_requests), hint: `${stats.by_status.pending} pending` },
    { label: 'Approved unchanged', value: pct(stats.approved_unchanged_rate), hint: '> 98% → limit too low?' },
    { label: 'Edited', value: pct(stats.edited_rate), hint: 'many → fix prompt or tool' },
    { label: 'Rejected', value: pct(stats.rejected_rate), hint: 'many → agent not ready' },
    {
      label: 'Median wait',
      value: stats.median_wait_minutes == null ? '—' : `${stats.median_wait_minutes} min`,
      hint: `timeout ${duration(stats.timeout_minutes * 60)}`,
    },
    {
      label: 'Refunded',
      value: eur(stats.auto_refunds.total_eur + stats.reviewed_refunds.total_eur),
      hint: `${stats.auto_refunds.count} auto · ${stats.reviewed_refunds.count} reviewed`,
    },
  ]
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        {tiles.map((t) => (
          <div key={t.label} className="rounded-xl bg-white p-4 ring-1 ring-stone-200">
            <p className="text-xs font-medium text-stone-500">{t.label}</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums text-stone-900">{t.value}</p>
            <p className="mt-0.5 text-xs text-stone-400">{t.hint}</p>
          </div>
        ))}
      </div>

      <div className="rounded-xl bg-brand-50 p-4 text-sm text-brand-900 ring-1 ring-brand-100">
        <p className="font-semibold">Policy</p>
        <p className="mt-1">
          Ask a person when <em>chance of a mistake × cost of the mistake &gt; cost of one review</em>. With a 2%
          error rate and €1 per review, refunds above <strong>{eur(stats.threshold_eur)}</strong> wait for a person.
          Unanswered requests are rejected after {duration(stats.timeout_minutes * 60)}: silence never counts as
          approval.
        </p>
        {stats.insights.length > 0 && (
          <ul className="mt-3 list-disc space-y-1 pl-5">
            {stats.insights.map((i) => (
              <li key={i}>{i}</li>
            ))}
          </ul>
        )}
        <button
          onClick={onExpire}
          className="mt-3 rounded-lg bg-white px-3 py-1.5 text-xs font-medium text-brand-800 ring-1 ring-brand-200 hover:bg-brand-100"
        >
          Run timeout job now (expire all pending)
        </button>
      </div>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-stone-700">Decision log</h3>
        {history.length === 0 ? (
          <p className="rounded-xl border border-dashed border-stone-300 px-4 py-6 text-center text-sm text-stone-500">
            No decisions yet.
          </p>
        ) : (
          <ul className="divide-y divide-stone-100 overflow-hidden rounded-xl bg-white ring-1 ring-stone-200">
            {history.map((a) => (
              <li key={a.id} className="flex items-start gap-3 px-4 py-3 text-sm">
                {a.reviewer ? (
                  <ReviewerAvatar name={a.reviewer.name} />
                ) : (
                  <span className="h-7 w-7 shrink-0 rounded-full bg-stone-200" />
                )}
                <div className="min-w-0 flex-1">
                  <p>
                    <span className="font-medium">{a.reviewer?.name ?? 'Waiting'}</span>{' '}
                    <span className="text-stone-500">{a.reviewer?.role}</span>
                  </p>
                  <p className="text-stone-700">
                    Agent proposed {eur(Number(a.proposed_args.amount_eur))} on {a.proposed_args.order_id}
                    {a.status === 'edited' && <> → refunded {eur(Number(a.executed_args?.amount_eur))}</>}
                    {a.decision?.message && <span className="text-stone-500"> · “{a.decision.message}”</span>}
                  </p>
                  <p className="text-xs text-stone-400">
                    asked {ago(a.created_at)} · {a.decided_at ? `answered after ${duration(a.wait_seconds)}` : 'not answered'}
                  </p>
                </div>
                <StatusPill status={a.status} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
