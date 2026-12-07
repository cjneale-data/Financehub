import { ArrowUp, History, MessageSquarePlus, Sparkles, Trash2, Wrench } from 'lucide-react'
import { Fragment, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { PageHeader, useShared } from '../App'
import { Skeleton, cx } from '../components/ui'
import { fmtDate, money, send } from '../lib/api'
import { useApi } from '../lib/hooks'

type Msg = { role: 'user' | 'assistant'; content: string; meta?: { tools?: string[]; seconds?: number } | null; error?: boolean }

const SUGGESTIONS = [
  'How much is left for groceries?',
  'Can I afford a $500 purchase this weekend?',
  'How am I doing on my budget this month?',
  'What bills are coming up before my next paycheck?',
  'Where did most of my money go last month?',
]

export default function Ask() {
  const { refresh } = useShared()
  const quick = useApi<any[]>('quick')
  const threads = useApi<any[]>('chat/threads')
  const [threadId, setThreadId] = useState<string | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<string | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const boxRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [msgs, status])

  // question handed over from Home (#/ask?q=...)
  useEffect(() => {
    const q = new URLSearchParams(window.location.hash.split('?')[1] ?? '').get('q')
    if (q) { history.replaceState(null, '', '#/ask'); ask(q) }
  }, [])

  async function ask(q: string) {
    q = q.trim()
    if (!q || busy) return
    setInput(''); setBusy(true); setStatus('Thinking')
    setMsgs(m => [...m, { role: 'user', content: q }, { role: 'assistant', content: '' }])
    const patchLast = (f: (m: Msg) => Msg) => setMsgs(ms => [...ms.slice(0, -1), f(ms[ms.length - 1])])
    try {
      const r = await fetch('/api/ask', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CFO': '1' },
        body: JSON.stringify({ question: q, thread_id: threadId }) })
      if (!r.ok || !r.body) throw new Error(`${r.status}`)
      const reader = r.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let i
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2)
          if (!line.startsWith('data: ')) continue
          const ev = JSON.parse(line.slice(6))
          if (ev.type === 'thread') setThreadId(ev.id)
          else if (ev.type === 'status') setStatus(ev.text)
          else if (ev.type === 'reset') patchLast(m => ({ ...m, content: '' }))
          else if (ev.type === 'text') { setStatus(null); patchLast(m => ({ ...m, content: m.content + ev.delta })) }
          else if (ev.type === 'error') patchLast(m => ({ ...m, content: m.content || ev.text, error: !m.content }))
          else if (ev.type === 'done') patchLast(m => ({ ...m, content: ev.text || m.content, meta: { tools: ev.tools, seconds: ev.seconds } }))
        }
      }
    } catch (e) {
      patchLast(m => ({ ...m, content: `Couldn't reach the app server (${e}). Is it still running on the PC?`, error: true }))
    } finally {
      setBusy(false); setStatus(null); threads.reload(); refresh()
      setTimeout(() => boxRef.current?.focus(), 50)
    }
  }

  async function open(id: string) {
    const t = await (await fetch(`/api/chat/threads/${id}`)).json()
    setThreadId(t.id); setMsgs(t.messages); setShowHistory(false)
  }

  const empty = msgs.length === 0

  return (
    <div className="flex min-h-[calc(100vh-7rem)] flex-col md:min-h-[calc(100vh-5rem)]">
      <PageHeader title="Ask" sub="Questions about your money, answered from your own numbers."
        right={<div className="flex gap-2">
          <button className="btn" onClick={() => setShowHistory(s => !s)}><History size={15} /> History</button>
          {!empty && <button className="btn" onClick={() => { setThreadId(null); setMsgs([]) }}><MessageSquarePlus size={15} /> New</button>}
        </div>} />

      {showHistory && (
        <div className="card fade-in mb-4 p-2">
          {!threads.data ? <Skeleton className="h-16" /> : threads.data.length === 0
            ? <div className="p-3 text-[13px] text-ink-3">No past conversations yet.</div>
            : threads.data.map(t => (
              <div key={t.id} className="group flex items-center gap-2 rounded-lg px-3 py-2 hover:bg-surface-2">
                <button className="min-w-0 flex-1 text-left" onClick={() => open(t.id)}>
                  <div className="truncate text-[13.5px] font-medium">{t.title}</div>
                  <div className="text-[11.5px] text-ink-3">{fmtDate(t.updated_at, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</div>
                </button>
                <button className="rounded p-1 text-ink-3 opacity-0 group-hover:opacity-100 hover:text-crit" title="Delete"
                  onClick={async () => { await send('DELETE', `chat/threads/${t.id}`); threads.reload(); if (t.id === threadId) { setThreadId(null); setMsgs([]) } }}>
                  <Trash2 size={14} /></button>
              </div>))}
        </div>
      )}

      {empty ? (
        <div className="fade-in">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {(quick.data ?? [0, 1, 2, 3].map(() => null)).map((q: any, i: number) => q ? (
              <div key={q.id} className="card p-4">
                <div className="label">{q.label}</div>
                <div className={cx('num mt-1 text-[22px] font-semibold tracking-[-0.02em]', q.value < 0 && 'text-crit')}>{money(q.value)}</div>
                <div className="mt-0.5 text-[12px] text-ink-3">{q.sub}</div>
              </div>) : <Skeleton key={i} className="h-[92px] rounded-2xl" />)}
          </div>
          <div className="mt-8 mb-3 flex items-center gap-2 text-[13px] font-medium text-ink-2"><Sparkles size={15} className="text-accent" /> Try asking</div>
          <div className="flex flex-wrap gap-2">
            {SUGGESTIONS.map(s => (
              <button key={s} onClick={() => ask(s)} className="rounded-full border border-line bg-surface px-3.5 py-2 text-[13px] text-ink-2 hover:border-accent hover:text-accent">{s}</button>))}
          </div>
        </div>
      ) : (
        <div className="flex-1 space-y-5 pb-4">
          {msgs.map((m, i) => m.role === 'user' ? (
            <div key={i} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-[14px] text-surface">{m.content}</div>
            </div>
          ) : (
            <div key={i} className="flex gap-3">
              <div className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-accent-soft text-accent"><Sparkles size={14} /></div>
              <div className="min-w-0 flex-1">
                {m.content
                  ? <div className={cx('card px-4 py-3 text-[14px] leading-relaxed', m.error && 'border-crit/30 bg-crit-soft text-crit')}><Markdown text={m.content} /></div>
                  : <div className="flex items-center gap-2 py-1.5 text-[13px] text-ink-3"><Dots />{status ?? 'Thinking'}…</div>}
                {m.meta?.tools && m.meta.tools.length > 0 && (
                  <div className="mt-1.5 flex items-center gap-1.5 text-[11.5px] text-ink-3">
                    <Wrench size={11} /> {[...new Set(m.meta.tools)].join(' · ')} · {m.meta.seconds}s
                  </div>)}
              </div>
            </div>))}
          <div ref={endRef} />
        </div>
      )}

      <div className="sticky bottom-[64px] -mx-4 mt-6 bg-[var(--bg)] px-4 pt-2 pb-2 md:bottom-0 md:mx-0 md:px-0 md:pb-4">
        <form className="card flex items-end gap-2 p-2 shadow-lg" onSubmit={e => { e.preventDefault(); ask(input) }}>
          <textarea ref={boxRef} rows={1} value={input} placeholder="Ask about your money…"
            className="max-h-36 min-h-[40px] flex-1 resize-none overflow-y-auto bg-transparent px-2 py-2 text-[16px] outline-none [scrollbar-width:none] md:text-[14.5px]"
            onChange={e => { setInput(e.target.value); e.target.style.height = 'auto'; e.target.style.height = e.target.scrollHeight + 'px' }}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(input) } }} />
          <button type="submit" disabled={busy || !input.trim()} aria-label="Send"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-accent text-white disabled:opacity-40"><ArrowUp size={18} /></button>
        </form>
        <div className="mt-1.5 hidden text-center text-[11px] text-ink-3 md:block">Answers use your local data and read-only tools. Decision support, not licensed advice.</div>
      </div>
    </div>
  )
}

function Dots() {
  return <span className="inline-flex gap-0.5">{[0, 1, 2].map(i => (
    <span key={i} className="h-1.5 w-1.5 animate-bounce rounded-full bg-ink-3" style={{ animationDelay: `${i * 120}ms` }} />))}</span>
}

/** Minimal markdown: paragraphs, "- " bullets, **bold**. Text only; no HTML is ever injected. */
function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = []
  let list: string[] = []
  const flush = () => { if (list.length) { blocks.push(<ul key={blocks.length} className="my-1.5 list-disc space-y-1 pl-5 marker:text-ink-3">{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>); list = [] } }
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    const b = line.match(/^\s*[-*•]\s+(.*)$/)
    if (b) { list.push(b[1]); continue }
    flush()
    if (line.trim()) blocks.push(<p key={blocks.length} className="my-1.5 first:mt-0 last:mb-0">{inline(line.replace(/^#+\s*/, ''))}</p>)
  }
  flush()
  return <>{blocks}</>
}

function inline(s: string): ReactNode {
  return s.split(/(\*\*[^*]+\*\*)/g).map((part, i) => part.startsWith('**') && part.endsWith('**')
    ? <strong key={i} className="font-semibold">{part.slice(2, -2)}</strong> : <Fragment key={i}>{part}</Fragment>)
}
