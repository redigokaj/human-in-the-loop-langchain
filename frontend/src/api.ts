export type ProviderId = 'groq' | 'anthropic' | 'openai'

export interface Reviewer {
  id: string
  name: string
  role: string
  limit_eur: number | null
}

export interface AppConfig {
  company_name: string
  assistant_name: string
  default_provider: ProviderId
  providers: { id: ProviderId; model: string; available: boolean }[]
  review_above_eur: number
  approval_timeout_minutes: number
  reviewers: Reviewer[]
}

export type ChatMessage =
  | { id: string; role: 'user' | 'assistant'; content: string }
  | { id: string; role: 'tool_call'; name: string; args: Record<string, unknown> }
  | { id: string; role: 'tool'; name: string; tool_call_id: string; content: string; status: string }

export type ApprovalStatus = 'pending' | 'approved' | 'edited' | 'rejected' | 'expired'

export interface Approval {
  id: string
  thread_id: string
  tool_call_id: string
  tool_name: string
  proposed_args: { order_id?: string; amount_eur?: number; reason?: string; [k: string]: unknown }
  executed_args: Record<string, unknown> | null
  description: string
  allowed_decisions: string[]
  status: ApprovalStatus
  decision: { type: string; message?: string } | null
  reviewer_id: string | null
  reviewer: Reviewer | null
  created_at: string
  decided_at: string | null
  wait_seconds: number
}

export interface ThreadView {
  thread_id: string
  provider: ProviderId
  messages: ChatMessage[]
  approvals: Approval[]
  waiting_for_review: boolean
}

export interface Conversation {
  thread_id: string
  provider: ProviderId
  title: string
  updated_at: string
  pending: number
}

export interface Order {
  id: string
  customer_name: string
  customer_email: string
  item: string
  amount_eur: number
  status: string
  purchased_at: string
  refunded_eur: number
  refundable_eur: number
}

export interface Refund {
  id: number
  order_id: string
  amount_eur: number
  reason: string
  thread_id: string | null
  created_at: string
  reviewed: boolean
  approval_status: ApprovalStatus | null
  reviewer: Reviewer | null
}

export interface Stats {
  threshold_eur: number
  timeout_minutes: number
  total_requests: number
  by_status: Record<ApprovalStatus, number>
  human_decisions: number
  approved_unchanged_rate: number | null
  edited_rate: number | null
  rejected_rate: number | null
  median_wait_minutes: number | null
  auto_refunds: { count: number; total_eur: number }
  reviewed_refunds: { count: number; total_eur: number }
  insights: string[]
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  config: () => request<AppConfig>('/config'),
  chat: (message: string, thread_id?: string | null, provider?: ProviderId) =>
    request<ThreadView>('/chat', {
      method: 'POST',
      body: JSON.stringify({ message, thread_id: thread_id ?? null, provider }),
    }),
  thread: (id: string) => request<ThreadView>(`/conversations/${id}`),
  conversations: () => request<Conversation[]>('/conversations'),
  approvals: (status?: ApprovalStatus) =>
    request<Approval[]>(`/approvals${status ? `?status=${status}` : ''}`),
  decide: (
    id: string,
    body: { reviewer_id: string; decision: 'approve' | 'edit' | 'reject'; amount_eur?: number; message?: string },
  ) => request<ThreadView>(`/approvals/${id}/decision`, { method: 'POST', body: JSON.stringify(body) }),
  expire: (older_than_minutes: number) =>
    request<{ expired: number }>('/approvals/expire', {
      method: 'POST',
      body: JSON.stringify({ older_than_minutes }),
    }),
  orders: () => request<Order[]>('/orders'),
  refunds: () => request<Refund[]>('/refunds'),
  stats: () => request<Stats>('/stats'),
}

export const eur = (n: number | undefined | null) =>
  n == null ? '—' : `€${n.toLocaleString('en-IE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export function ago(iso: string): string {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  if (s < 60) return `${Math.round(s)}s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86400)} d ago`
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`
  return `${(seconds / 3600).toFixed(1)} h`
}
