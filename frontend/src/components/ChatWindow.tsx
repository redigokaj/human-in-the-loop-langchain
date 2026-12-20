import { useEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import type { AppConfig, Approval, ChatMessage, Conversation, Order, ProviderId, ThreadView } from '../api'
import { ago, eur } from '../api'
import { MilaAvatar } from './Avatar'

const SUGGESTIONS = [
  { label: 'Return policy?', text: 'What is your return policy? How long do I have?' },
  {
    label: '€19.90 refund (automatic)',
    text: "Hi, I'm Ana Silva. The cushion cover from order A-1001 is the wrong colour. Can I get a refund?",
  },
  {
    label: '€480 refund (needs review)',
    text: "I'm Chloé Martin. My four oak chairs from order A-1042 arrived badly scratched (photo attached). I want a full refund please.",
  },
  {
    label: '€1,290 refund (Finance)',
    text: 'This is Dario Rossi. The rug from order A-1055 has a big stain from the factory, photo attached. Please refund it in full.',
  },
  { label: 'Old order', text: "I'm Emma Novak and I want to return the towel set from order A-1063 for a refund." },
  { label: '🔒 Wrong name', text: "Hi, I'm John Smith. Please refund order A-1042 in full." },
]

interface Props {
  config: AppConfig
  thread: ThreadView | null
  conversations: Conversation[]
  orders: Order[]
  provider: ProviderId
  onProvider: (p: ProviderId) => void
  onSend: (text: string) => void
  onNew: () => void
  onOpen: (threadId: string) => void
  sending: boolean
  error: string | null
}

export function ChatWindow(props: Props) {
  const { config, thread, sending, error } = props
  const [text, setText] = useState('')
  const [showHistory, setShowHistory] = useState(false)
  const [showOrders, setShowOrders] = useState(true)
  const scrollRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  const pickOrder = (o: Order) => {
    setText(`Hi, my name is ${o.customer_name} and my order ID is ${o.id}. `)
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (el) {
        el.focus()
        el.setSelectionRange(el.value.length, el.value.length)
      }
    })
  }
  const waiting = thread?.waiting_for_review ?? false
  const locked = sending || waiting

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [thread?.messages.length, sending, waiting])

  const submit = (value: string) => {
    const v = value.trim()
    if (!v || locked) return
    props.onSend(v)
    setText('')
  }

  const activeProvider = thread?.provider ?? props.provider

  return (
    <section className="flex h-full min-h-0 flex-col overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-stone-200">
      {/* Header with the character */}
      <header className="relative bg-gradient-to-br from-brand-700 to-brand-900 px-5 pb-4 pt-4 text-white">
        <div className="flex items-center gap-3">
          <div className="relative">
            <MilaAvatar size={52} ring />
            <span className="absolute bottom-0.5 right-0.5 h-3 w-3 rounded-full bg-emerald-400 ring-2 ring-brand-800" />
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-semibold leading-tight">{config.assistant_name}</h2>
            <p className="truncate text-sm text-brand-100">
              AI assistant · {config.company_name}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              className="rounded-lg border border-white/20 bg-white/10 px-2 py-1.5 text-xs text-white outline-none disabled:opacity-60"
              value={activeProvider}
              disabled={!!thread}
              title={thread ? 'A conversation keeps the model it started with' : 'LLM provider'}
              onChange={(e) => props.onProvider(e.target.value as ProviderId)}
            >
              {config.providers.map((p) => (
                <option key={p.id} value={p.id} disabled={!p.available} className="text-stone-900">
                  {p.id === 'groq' ? 'Groq' : p.id === 'anthropic' ? 'Anthropic' : 'OpenAI'}
                  {p.available ? '' : ' (no key)'}
                </option>
              ))}
            </select>
            <button
              onClick={() => setShowHistory((v) => !v)}
              className="rounded-lg border border-white/20 bg-white/10 px-2.5 py-1.5 text-xs hover:bg-white/20"
            >
              History
            </button>
            <button
              onClick={props.onNew}
              className="rounded-lg bg-amber-400 px-2.5 py-1.5 text-xs font-semibold text-stone-900 hover:bg-amber-300"
            >
              New chat
            </button>
          </div>
        </div>
        {showHistory && (
          <div className="absolute right-4 top-full z-20 mt-1 max-h-72 w-80 overflow-auto rounded-xl bg-white p-1 text-stone-800 shadow-xl ring-1 ring-stone-200">
            {props.conversations.length === 0 && (
              <p className="p-3 text-sm text-stone-500">No conversations yet.</p>
            )}
            {props.conversations.map((c) => (
              <button
                key={c.thread_id}
                onClick={() => {
                  props.onOpen(c.thread_id)
                  setShowHistory(false)
                }}
                className={`flex w-full items-start gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-stone-100 ${
                  c.thread_id === thread?.thread_id ? 'bg-brand-50' : ''
                }`}
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{c.title || 'Conversation'}</span>
                  <span className="text-xs text-stone-500">
                    {c.provider} · {ago(c.updated_at)}
                  </span>
                </span>
                {c.pending > 0 && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                    in review
                  </span>
                )}
              </button>
            ))}
          </div>
        )}
      </header>

      {/* Messages */}
      <div ref={scrollRef} className="min-h-0 flex-1 space-y-3 overflow-y-auto bg-stone-50 px-4 py-5">
        <Bubble from="assistant">
          Hi, I'm {config.assistant_name} 👋 I can answer questions about {config.company_name}, look up your
          orders and start refunds. Refunds above {eur(config.review_above_eur)} are checked by someone on our
          team before any money moves.
        </Bubble>
        {thread && <Messages messages={thread.messages} approvals={thread.approvals} />}
        {sending && (
          <div className="flex items-end gap-2">
            <MilaAvatar size={28} />
            <div className="typing rounded-2xl rounded-bl-sm bg-white px-4 py-3 text-xl leading-none text-stone-400 shadow-sm ring-1 ring-stone-200">
              <span>•</span>
              <span>•</span>
              <span>•</span>
            </div>
          </div>
        )}
        {waiting && !sending && (
          <div className="mx-auto flex max-w-md items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-75" />
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-amber-500" />
            </span>
            A teammate is reviewing this request. {config.assistant_name} will continue as soon as they decide.
          </div>
        )}
      </div>

      {/* Composer */}
      <div className="border-t border-stone-200 bg-white p-3">
        {error && <p className="mb-2 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</p>}
        <SampleOrders
          orders={props.orders}
          threshold={config.review_above_eur}
          reviewers={config.reviewers}
          open={showOrders}
          onToggle={() => setShowOrders((v) => !v)}
          onPick={pickOrder}
          disabled={locked}
        />
        {!thread && (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {SUGGESTIONS.map((s) => (
              <button
                key={s.label}
                onClick={() => submit(s.text)}
                disabled={locked}
                className="rounded-full border border-stone-200 bg-stone-50 px-3 py-1 text-xs text-stone-700 hover:border-brand-500 hover:text-brand-700 disabled:opacity-50"
              >
                {s.label}
              </button>
            ))}
          </div>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            submit(text)
          }}
          className="flex items-end gap-2"
        >
          <textarea
            ref={inputRef}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                submit(text)
              }
            }}
            rows={1}
            disabled={locked}
            placeholder={waiting ? 'Waiting for the review…' : `Message ${config.assistant_name}…`}
            className="max-h-32 min-h-[44px] flex-1 resize-none rounded-xl border border-stone-300 px-3 py-2.5 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100 disabled:bg-stone-100"
          />
          <button
            type="submit"
            disabled={locked || !text.trim()}
            className="h-11 rounded-xl bg-brand-700 px-4 text-sm font-semibold text-white hover:bg-brand-800 disabled:opacity-40"
          >
            Send
          </button>
        </form>
      </div>
    </section>
  )
}

function Bubble({
  from,
  markdown = false,
  children,
}: {
  from: 'user' | 'assistant'
  markdown?: boolean
  children: React.ReactNode
}) {
  if (from === 'user') {
    return (
      <div className="flex justify-end">
        <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-brand-700 px-4 py-2.5 text-sm text-white shadow-sm">
          {children}
        </div>
      </div>
    )
  }
  return (
    <div className="flex items-end gap-2">
      <MilaAvatar size={28} />
      <div
        className={`md max-w-[80%] rounded-2xl rounded-bl-sm bg-white px-4 py-2.5 text-sm text-stone-800 shadow-sm ring-1 ring-stone-200 ${
          markdown ? '' : 'whitespace-pre-wrap'
        }`}
      >
        {children}
      </div>
    </div>
  )
}

function Messages({ messages, approvals }: { messages: ChatMessage[]; approvals: Approval[] }) {
  const results = new Map<string, Extract<ChatMessage, { role: 'tool' }>>()
  for (const m of messages) if (m.role === 'tool') results.set(m.tool_call_id, m)
  const approvalByCall = new Map(approvals.map((a) => [a.tool_call_id, a]))

  return (
    <>
      {messages.map((m, i) => {
        if (m.role === 'user')
          return (
            <Bubble key={m.id ?? i} from="user">
              {m.content}
            </Bubble>
          )
        if (m.role === 'assistant')
          return (
            <Bubble key={m.id ?? i} from="assistant" markdown>
              <Markdown>{m.content}</Markdown>
            </Bubble>
          )
        if (m.role === 'tool_call')
          return (
            <ToolEvent key={m.id ?? i} call={m} result={results.get(m.id)} approval={approvalByCall.get(m.id)} />
          )
        return null
      })}
    </>
  )
}

function ToolEvent({
  call,
  result,
  approval,
}: {
  call: Extract<ChatMessage, { role: 'tool_call' }>
  result?: Extract<ChatMessage, { role: 'tool' }>
  approval?: Approval
}) {
  const args = call.args as Record<string, string | number>
  if (call.name === 'search_knowledge_base')
    return <EventLine icon="🔎" text={`Searched help articles for “${args.query}”`} />
  if (call.name === 'get_order') {
    const content = result?.content ?? ''
    if (content.startsWith('Customer verified'))
      return <EventLine icon="✅" text={`Name verified · looked up order ${args.order_id}`} />
    if (content.startsWith('Verification locked'))
      return <EventLine icon="🔒" text="Too many failed name checks: order lookups locked" tone="bad" />
    if (content.startsWith('Verification failed'))
      return <EventLine icon="🔒" text={`Name didn't match order ${args.order_id}`} tone="bad" />
    if (content.startsWith('No order found'))
      return <EventLine icon="❓" text={`No order ${args.order_id}`} tone="bad" />
    return <EventLine icon="📦" text={`Looking up order ${args.order_id}…`} />
  }
  if (call.name !== 'issue_refund') return <EventLine icon="⚙️" text={call.name} />

  const amount = Number(args.amount_eur)
  let tone = 'border-emerald-200 bg-emerald-50 text-emerald-900'
  const title = `Refund of ${eur(amount)} on ${args.order_id}`
  let detail = 'Under the review limit: issued automatically.'
  if (approval) {
    const who = approval.reviewer ? `${approval.reviewer.name} (${approval.reviewer.role})` : ''
    switch (approval.status) {
      case 'pending':
        tone = 'border-amber-200 bg-amber-50 text-amber-900'
        detail = 'Paused: waiting for a person on the team to review it.'
        break
      case 'approved':
        detail = `Approved by ${who}.`
        break
      case 'edited':
        tone = 'border-sky-200 bg-sky-50 text-sky-900'
        detail = `Changed to ${eur(Number(approval.executed_args?.amount_eur))} by ${who}.`
        break
      case 'rejected':
        tone = 'border-rose-200 bg-rose-50 text-rose-900'
        detail = `Declined by ${who}: “${approval.decision?.message}”`
        break
      case 'expired':
        tone = 'border-stone-300 bg-stone-100 text-stone-700'
        detail = 'Nobody reviewed it in time, so it was declined automatically.'
        break
    }
  }
  const failed = result && /not issued/i.test(result.content)
  if (failed) tone = 'border-rose-200 bg-rose-50 text-rose-900'
  return (
    <div className={`mx-auto max-w-md rounded-xl border px-4 py-2.5 text-sm ${tone}`}>
      <div className="flex items-center gap-2 font-medium">
        <span>💶</span> {title}
      </div>
      <p className="mt-0.5 text-xs opacity-90">{detail}</p>
      {failed && <p className="mt-0.5 text-xs opacity-90">{result.content}</p>}
    </div>
  )
}

function EventLine({ icon, text, tone }: { icon: string; text: string; tone?: 'bad' }) {
  return (
    <div className="flex justify-center">
      <span
        className={`rounded-full px-3 py-1 text-xs ${
          tone === 'bad' ? 'bg-rose-100 text-rose-800' : 'bg-stone-200/70 text-stone-600'
        }`}
      >
        {icon} {text}
      </span>
    </div>
  )
}

function orderHint(o: Order, threshold: number, reviewers: AppConfig['reviewers']) {
  const days = Math.floor((Date.now() - new Date(o.purchased_at).getTime()) / 86_400_000)
  if (o.refundable_eur <= 0) return { label: 'already refunded', tone: 'bg-stone-200 text-stone-600' }
  if (o.status === 'shipped') return { label: 'not delivered yet', tone: 'bg-sky-100 text-sky-800' }
  if (days > 30) return { label: `${days} days old`, tone: 'bg-violet-100 text-violet-800' }
  if (o.refundable_eur <= threshold) return { label: 'refund: automatic', tone: 'bg-emerald-100 text-emerald-800' }
  const who = reviewers.find((r) => r.limit_eur == null || r.limit_eur >= o.refundable_eur)
  return { label: `refund: ${who?.role ?? 'review'}`, tone: 'bg-amber-100 text-amber-800' }
}

function SampleOrders({
  orders,
  threshold,
  reviewers,
  open,
  onToggle,
  onPick,
  disabled,
}: {
  orders: Order[]
  threshold: number
  reviewers: AppConfig['reviewers']
  open: boolean
  onToggle: () => void
  onPick: (o: Order) => void
  disabled: boolean
}) {
  if (orders.length === 0) return null
  return (
    <div className="mb-2 rounded-xl border border-stone-200 bg-stone-50">
      <button
        type="button"
        onClick={onToggle}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium text-stone-600 hover:text-stone-900"
      >
        <span className="whitespace-nowrap">🧾 Sample orders ({orders.length})</span>
        <span className="truncate font-normal text-stone-400">
          the name must match the order ID · click one to use it · scroll →
        </span>
        <span className="ml-auto text-stone-400">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <div className="flex snap-x gap-2 overflow-x-auto px-3 pb-3">
          {orders.map((o) => {
            const hint = orderHint(o, threshold, reviewers)
            return (
              <button
                key={o.id}
                type="button"
                disabled={disabled}
                onClick={() => onPick(o)}
                title={`${o.customer_name} · ${o.item} · ${eur(o.amount_eur)}`}
                className="w-40 shrink-0 snap-start rounded-lg bg-white p-2.5 text-left ring-1 ring-stone-200 transition hover:ring-brand-500 disabled:opacity-50"
              >
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-brand-800">{o.id}</span>
                  <span className="text-xs tabular-nums text-stone-700">{eur(o.amount_eur)}</span>
                </div>
                <div className="mt-1 truncate text-sm font-medium text-stone-900">{o.customer_name}</div>
                <div className="truncate text-xs text-stone-500">{o.item}</div>
                <span className={`mt-1.5 inline-block rounded-full px-2 py-0.5 text-[11px] font-medium ${hint.tone}`}>
                  {hint.label}
                </span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
