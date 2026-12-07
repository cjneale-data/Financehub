import { CalendarRange, FlaskConical, Inbox, LayoutGrid, List, PieChart, RefreshCw, ShieldAlert, Sparkles } from 'lucide-react'
import { createContext, useContext, useEffect } from 'react'
import type { Category } from './components/ui'
import { ToastHost, cx } from './components/ui'
import { useApi, useHashRoute } from './lib/hooks'
import { fmtDate } from './lib/api'
import Home from './pages/Home'
import Review from './pages/Review'
import Transactions from './pages/Transactions'
import Plan from './pages/Plan'
import Budget from './pages/Budget'
import Ask from './pages/Ask'
import Issues from './pages/Issues'
import Receipts from './pages/Receipts'
import Studies from './pages/Studies'

type Shared = { categories: Category[]; summary: any; refresh: () => void; go: (r: string) => void }
const Ctx = createContext<Shared>({ categories: [], summary: null, refresh: () => {}, go: () => {} })
export const useShared = () => useContext(Ctx)

const NAV = [
  { id: 'home', label: 'Home', icon: LayoutGrid },
  { id: 'review', label: 'Review', icon: Inbox },
  { id: 'ask', label: 'Ask', icon: Sparkles },
  { id: 'transactions', label: 'Activity', icon: List },
  { id: 'plan', label: 'Plan', icon: CalendarRange },
  { id: 'budget', label: 'Budget', icon: PieChart },
  { id: 'scenarios', label: 'Scenarios', icon: FlaskConical },
  { id: 'issues', label: 'Issues', icon: ShieldAlert },
]

export default function App() {
  const [route, go] = useHashRoute()
  const cats = useApi<Category[]>('categories')
  const sum = useApi('summary')
  const me = useApi<{ app_name?: string }>('me')
  const appName = me.data?.app_name ?? 'Finance Hub'
  useEffect(() => { if (me.data?.app_name) document.title = me.data.app_name }, [me.data])
  const page = route.split('?')[0]
  const toReview = sum.data?.to_review ?? 0
  const shared: Shared = { categories: cats.data ?? [], summary: sum.data, refresh: sum.reload, go }
  const Page = { home: Home, review: Review, transactions: Transactions, plan: Plan, budget: Budget, ask: Ask, issues: Issues, receipts: Receipts, scenarios: Studies }[page] ?? Home

  return (
    <Ctx.Provider value={shared}>
      <ToastHost>
        <div className="flex min-h-full">
          {/* desktop sidebar */}
          <aside className="sticky top-0 hidden h-screen w-[232px] shrink-0 flex-col border-r border-line px-3 py-5 md:flex">
            <div className="mb-7 flex items-center gap-2.5 px-3">
              <img src="/favicon.svg" className="h-7 w-7" alt="" />
              <div className="text-[15px] font-semibold tracking-[-0.01em]">{appName}</div>
            </div>
            <nav className="flex flex-col gap-0.5">
              {NAV.map(n => (
                <a key={n.id} href={`#/${n.id}`}
                  className={cx('flex items-center gap-3 rounded-lg px-3 py-2 text-[14px] font-medium transition-colors',
                    page === n.id ? 'bg-surface text-ink shadow-[var(--shadow)] ring-1 ring-line' : 'text-ink-2 hover:bg-surface-2')}>
                  <n.icon size={17} strokeWidth={1.9} />
                  {n.label}
                  {n.id === 'review' && toReview > 0 && (
                    <span className="ml-auto rounded-full bg-accent px-1.5 text-[11px] font-semibold leading-[18px] text-white num">{toReview}</span>
                  )}
                </a>
              ))}
            </nav>
            <div className="mt-auto space-y-1 px-3 text-[11.5px] text-ink-3">
              {sum.data?.last_sync && (
                <div className="flex items-center gap-1.5"><RefreshCw size={11} />
                  Synced {fmtDate(sum.data.last_sync.ran_at, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}
                </div>
              )}
              <div>Private · runs on this PC</div>
            </div>
          </aside>

          <main className="min-w-0 flex-1 pb-28 md:pb-12">
            <div className="mx-auto max-w-[1180px] px-4 pt-5 md:px-8 md:pt-8">
              <Page key={page} />
            </div>
          </main>

          {/* phone tab bar */}
          <nav className="safe-bottom fixed inset-x-0 bottom-0 z-30 grid grid-cols-8 border-t border-line bg-surface/90 backdrop-blur-md md:hidden">
            {NAV.map(n => (
              <a key={n.id} href={`#/${n.id}`}
                className={cx('relative flex min-w-0 flex-col items-center gap-0.5 pt-2.5 pb-2 text-[10px] font-medium', page === n.id ? 'text-accent' : 'text-ink-3')}>
                <n.icon size={20} strokeWidth={page === n.id ? 2.2 : 1.8} />
                {n.label}
                {n.id === 'review' && toReview > 0 && (
                  <span className="absolute top-1.5 left-1/2 ml-2 rounded-full bg-accent px-1 text-[10px] font-semibold leading-4 text-white num">{toReview}</span>
                )}
              </a>
            ))}
          </nav>
        </div>
      </ToastHost>
    </Ctx.Provider>
  )
}

export function PageHeader({ title, sub, right }: { title: string; sub?: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-[26px] font-semibold tracking-[-0.025em] md:text-[30px]">{title}</h1>
        {sub && <div className="mt-1 text-[14px] text-ink-3">{sub}</div>}
      </div>
      {right}
    </div>
  )
}
