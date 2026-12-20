import { useCallback, useEffect, useState } from 'react'
import type { AppConfig, Approval, Conversation, Order, ProviderId, Refund, Reviewer, Stats, ThreadView } from './api'
import { ApiError, api, eur } from './api'
import { ChatWindow } from './components/ChatWindow'
import { MetricsPanel, OrdersPanel } from './components/Panels'
import { ReviewQueue } from './components/ReviewQueue'

type Tab = 'queue' | 'orders' | 'metrics'
const THREAD_KEY = 'hitl.thread'

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [bootError, setBootError] = useState<string | null>(null)
  const [provider, setProvider] = useState<ProviderId>('groq')
  const [thread, setThread] = useState<ThreadView | null>(null)
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [sending, setSending] = useState(false)
  const [chatError, setChatError] = useState<string | null>(null)

  const [tab, setTab] = useState<Tab>('queue')
  const [reviewer, setReviewer] = useState<Reviewer | null>(null)
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [orders, setOrders] = useState<Order[]>([])
  const [refunds, setRefunds] = useState<Refund[]>([])
  const [stats, setStats] = useState<Stats | null>(null)

  useEffect(() => {
    api
      .config()
      .then((c) => {
        setConfig(c)
        setProvider(c.default_provider)
        setReviewer(c.reviewers[0])
      })
      .catch((e) => setBootError(String(e)))
    const saved = localStorage.getItem(THREAD_KEY)
    if (saved) api.thread(saved).then(setThread).catch(() => localStorage.removeItem(THREAD_KEY))
  }, [])

  const refreshBackoffice = useCallback(async () => {
    const [a, o, r, s, c] = await Promise.all([
      api.approvals(),
      api.orders(),
      api.refunds(),
      api.stats(),
      api.conversations(),
    ])
    setApprovals(a)
    setOrders(o)
    setRefunds(r)
    setStats(s)
    setConversations(c)
  }, [])

  // Poll: the reviewer and the customer are usually different people in different places.
  useEffect(() => {
    refreshBackoffice().catch(() => {})
    const t = setInterval(() => refreshBackoffice().catch(() => {}), 3000)
    return () => clearInterval(t)
  }, [refreshBackoffice])

  useEffect(() => {
    if (!thread?.waiting_for_review) return
    const t = setInterval(() => {
      api.thread(thread.thread_id).then(setThread).catch(() => {})
    }, 2000)
    return () => clearInterval(t)
  }, [thread?.thread_id, thread?.waiting_for_review])

  const openThread = (id: string) => {
    localStorage.setItem(THREAD_KEY, id)
    setChatError(null)
    api.thread(id).then(setThread).catch((e) => setChatError(String(e)))
  }

  const send = async (text: string) => {
    setSending(true)
    setChatError(null)
    // Optimistic user bubble
    setThread((t) =>
      t
        ? { ...t, messages: [...t.messages, { id: `tmp-${Date.now()}`, role: 'user', content: text }] }
        : {
            thread_id: '',
            provider,
            approvals: [],
            waiting_for_review: false,
            messages: [{ id: `tmp-${Date.now()}`, role: 'user', content: text }],
          },
    )
    try {
      const view = await api.chat(text, thread?.thread_id || null, provider)
      localStorage.setItem(THREAD_KEY, view.thread_id)
      setThread(view)
      refreshBackoffice().catch(() => {})
    } catch (e) {
      setChatError(e instanceof ApiError ? e.message : String(e))
      if (thread) api.thread(thread.thread_id).then(setThread).catch(() => {})
      else setThread(null)
    } finally {
      setSending(false)
    }
  }

  const newChat = () => {
    localStorage.removeItem(THREAD_KEY)
    setThread(null)
    setChatError(null)
  }

  const onDecided = (threadId: string) => {
    refreshBackoffice().catch(() => {})
    if (thread?.thread_id === threadId) api.thread(threadId).then(setThread).catch(() => {})
  }

  if (bootError)
    return (
      <div className="flex h-full items-center justify-center p-8 text-center text-stone-600">
        <div>
          <p className="font-semibold">Can't reach the API.</p>
          <p className="mt-1 text-sm">Start the backend with <code className="rounded bg-stone-200 px-1">uv run hitl</code>.</p>
        </div>
      </div>
    )
  if (!config || !reviewer) return <div className="p-8 text-stone-500">Loading…</div>

  const pending = approvals.filter((a) => a.status === 'pending')
  const history = approvals.filter((a) => a.status !== 'pending')

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-3 border-b border-stone-200 bg-white px-6 py-3">
        <img src="/favicon.svg" alt="" className="h-8 w-8" />
        <div>
          <h1 className="text-base font-semibold leading-tight text-stone-900">{config.company_name}</h1>
          <p className="text-xs text-stone-500">Human in the loop with LangChain middleware</p>
        </div>
        <div className="ml-auto hidden items-center gap-2 text-xs text-stone-600 sm:flex">
          <span className="rounded-full bg-stone-100 px-3 py-1">
            Review above <strong>{eur(config.review_above_eur)}</strong>
          </span>
          <span className="rounded-full bg-stone-100 px-3 py-1">
            Model: <strong>{config.providers.find((p) => p.id === (thread?.provider ?? provider))?.model}</strong>
          </span>
        </div>
      </header>

      <main className="grid min-h-0 flex-1 grid-cols-1 gap-5 p-5 lg:grid-cols-[minmax(380px,5fr)_7fr]">
        <div className="h-[75vh] min-h-0 lg:h-auto">
          <ChatWindow
            config={config}
            thread={thread}
            conversations={conversations}
            orders={orders}
            provider={provider}
            onProvider={setProvider}
            onSend={send}
            onNew={newChat}
            onOpen={openThread}
            sending={sending}
            error={chatError}
          />
        </div>

        <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-stone-200">
          <div className="flex items-center gap-1 border-b border-stone-200 px-4 pt-3">
            <h2 className="mr-4 pb-3 text-sm font-semibold text-stone-900">Team console</h2>
            {(
              [
                ['queue', `Review queue`],
                ['orders', 'Orders & refunds'],
                ['metrics', 'Decisions & metrics'],
              ] as [Tab, string][]
            ).map(([id, label]) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`-mb-px flex items-center gap-2 border-b-2 px-3 pb-3 text-sm ${
                  tab === id ? 'border-brand-700 font-medium text-brand-800' : 'border-transparent text-stone-500 hover:text-stone-800'
                }`}
              >
                {label}
                {id === 'queue' && pending.length > 0 && (
                  <span className="rounded-full bg-amber-500 px-1.5 text-xs font-semibold text-white">{pending.length}</span>
                )}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            {tab === 'queue' && (
              <ReviewQueue
                config={config}
                reviewer={reviewer}
                onReviewer={setReviewer}
                pending={pending}
                onDecided={onDecided}
                onOpenThread={openThread}
              />
            )}
            {tab === 'orders' && <OrdersPanel orders={orders} refunds={refunds} />}
            {tab === 'metrics' && (
              <MetricsPanel
                stats={stats}
                history={history}
                onExpire={() => api.expire(0).then(() => onDecided(thread?.thread_id ?? ''))}
              />
            )}
          </div>
        </section>
      </main>
    </div>
  )
}
