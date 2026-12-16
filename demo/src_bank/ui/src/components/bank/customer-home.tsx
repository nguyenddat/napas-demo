import { useCallback, useEffect, useState } from 'react'
import { ArrowDownLeft, ArrowUpRight, Check, Copy, History, House, QrCode, RefreshCw, Send } from 'lucide-react'
import { LiquidTabs } from '@/components/liquid-tabs'
import { SegmentedControl } from '@/components/segmented-control'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { Spinner } from '@/components/ui/spinner'
import { ActivityList, ActivitySheet, GroupedActivityList, fromIncoming, fromTransfer, type Activity } from '@/components/bank/activity'
import { BalanceCard } from '@/components/bank/balance-card'
import { Feedback, type Message } from '@/components/bank/feedback'
import { TopBar } from '@/components/bank/top-bar'
import { TransferView } from '@/components/bank/transfer-view'
import { api, type Account, type Bank, type Incoming, type Transfer, type User } from '@/lib/api'
import { cn } from '@/lib/utils'

type View = 'home' | 'transfer' | 'history'
type Filter = 'all' | 'out' | 'in'

const NAV = [
  { value: 'home', label: 'Trang chủ', icon: <House /> },
  { value: 'transfer', label: 'Chuyển tiền', icon: <Send /> },
  { value: 'history', label: 'Lịch sử', icon: <History /> },
]
const FILTERS = [
  { value: 'all', label: 'Tất cả' },
  { value: 'out', label: 'Tiền đi' },
  { value: 'in', label: 'Tiền đến' },
]

type Props = { bank: Bank; user: User; onLogout: () => void }

export function CustomerHome({ bank, user, onLogout }: Props) {
  const [accounts, setAccounts] = useState<Account[]>([])
  const [transfers, setTransfers] = useState<Transfer[]>([])
  const [incoming, setIncoming] = useState<Incoming[]>([])
  const [view, setView] = useState<View>('home')
  const [filter, setFilter] = useState<Filter>('all')
  const [hidden, setHidden] = useState(false)
  const [selected, setSelected] = useState<Activity | null>(null)
  const [receiving, setReceiving] = useState(false)
  const [message, setMessage] = useState<Message | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  const refresh = useCallback(async () => {
    const [nextAccounts, nextTransfers, nextIncoming] = await Promise.all([
      api<Account[]>('accounts'),
      api<Transfer[]>('transfers'),
      api<Incoming[]>('incoming'),
    ])
    setAccounts(nextAccounts)
    setTransfers(nextTransfers)
    setIncoming(nextIncoming)
  }, [])

  useEffect(() => {
    refresh().catch((error: Error) => setMessage({ tone: 'error', text: error.message }))
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh().catch(() => {})
    }, 5000)
    return () => window.clearInterval(timer)
  }, [refresh])

  async function manualRefresh() {
    setRefreshing(true)
    try {
      await refresh()
      setMessage(null)
    } catch (error) {
      setMessage({ tone: 'error', text: (error as Error).message })
    } finally {
      setRefreshing(false)
    }
  }

  function go(next: View, nextFilter?: Filter) {
    setView(next)
    if (nextFilter) setFilter(nextFilter)
    setMessage(null)
    window.scrollTo({ top: 0 })
  }

  const activities = [...transfers.map(fromTransfer), ...incoming.map(fromIncoming)].sort((a, b) => b.time.localeCompare(a.time))
  const filtered = filter === 'all' ? activities : activities.filter((activity) => activity.direction === filter)
  const actions = [
    { label: 'Chuyển tiền', icon: ArrowUpRight, onClick: () => go('transfer'), primary: true },
    { label: 'Nhận tiền', icon: QrCode, onClick: () => setReceiving(true) },
    { label: 'Tiền đến', icon: ArrowDownLeft, onClick: () => go('history', 'in') },
    { label: 'Lịch sử', icon: History, onClick: () => go('history', 'all') },
  ]

  // Chuyển tiền là luồng nhiều bước toàn màn hình, không hiện thanh điều hướng chính.
  if (view === 'transfer') return <TransferView bank={bank} user={user} accounts={accounts} onSent={refresh} onDone={() => go('home')} />

  return (
    <div className="relative flex min-h-dvh flex-col bg-background">
      <TopBar user={user} onLogout={onLogout} />

      <main className="flex flex-1 flex-col gap-6 px-5 pt-1 pb-[calc(max(env(safe-area-inset-bottom),1rem)+6.5rem)]">
        {view === 'home' && (
          <>
            {accounts.map((account) => (
              <BalanceCard key={account.id} account={account} holder={user.name} hidden={hidden} onToggle={() => setHidden(!hidden)} />
            ))}
            <nav aria-label="Thao tác nhanh" className="grid grid-cols-4 gap-1">
              {actions.map(({ label, icon: Icon, onClick, primary }) => (
                <button key={label} type="button" onClick={onClick} className="group flex flex-col items-center gap-2 text-[13px] font-medium focus-visible:outline-none">
                  <span
                    className={cn(
                      'grid size-[60px] place-items-center rounded-full transition-[scale,box-shadow] duration-200 group-focus-visible:ring-3 group-focus-visible:ring-ring/40 group-active:scale-[0.94] [&_svg]:size-6',
                      primary
                        ? 'bg-highlight text-highlight-foreground shadow-[0_8px_20px_-8px_var(--highlight)]'
                        : 'bg-card shadow-[0_1px_2px_rgb(0_0_0/0.05)] ring-1 ring-border/70',
                    )}
                  >
                    <Icon strokeWidth={2} />
                  </span>
                  {label}
                </button>
              ))}
            </nav>
            <Feedback message={message} />
            <section className="rounded-[30px] bg-card px-5 pt-5 pb-3 shadow-xs ring-1 ring-border/60" aria-labelledby="recent-title">
              <div className="mb-1.5 flex items-center justify-between">
                <h2 id="recent-title" className="text-[19px] font-semibold tracking-tight">
                  Giao dịch
                </h2>
                <button type="button" onClick={() => go('history', 'all')} className="text-sm font-medium text-muted-foreground hover:text-foreground">
                  Xem tất cả
                </button>
              </div>
              <ActivityList items={activities.slice(0, 5)} empty="Chưa có giao dịch nào" onOpen={setSelected} />
            </section>
          </>
        )}

        {view === 'history' && (
          <>
            <div className="flex items-center justify-between gap-3 px-1">
              <h1 className="text-[26px] font-semibold tracking-tight">Lịch sử</h1>
              <Button variant="outline" size="icon-lg" onClick={manualRefresh} disabled={refreshing} aria-label="Làm mới" className="size-11 rounded-full bg-card shadow-xs">
                {refreshing ? <Spinner /> : <RefreshCw />}
              </Button>
            </div>
            <SegmentedControl label="Lọc giao dịch" block options={FILTERS} value={filter} onValueChange={(value) => setFilter(value as Filter)} />
            <Feedback message={message} />
            <GroupedActivityList items={filtered} empty={filter === 'in' ? 'Chưa có tiền đến' : filter === 'out' ? 'Chưa có giao dịch chuyển đi' : 'Chưa có giao dịch nào'} onOpen={setSelected} />
          </>
        )}
      </main>

      <div className="pointer-events-none fixed inset-x-0 bottom-0 z-40 mx-auto max-w-[440px] px-6 pb-[max(env(safe-area-inset-bottom),1rem)]">
        <div className="pointer-events-auto rounded-full bg-card/90 p-1.5 shadow-[0_1px_2px_rgb(0_0_0/0.06),0_16px_36px_-12px_rgb(0_0_0/0.28)] ring-1 ring-border/70 backdrop-blur-xl">
          <LiquidTabs
            label="Điều hướng chính"
            size="nav"
            block
            className="bg-transparent! shadow-none! outline-0!"
            tabs={NAV.map((tab) => ({ ...tab, color: 'var(--highlight)', foreground: 'var(--highlight-foreground)' }))}
            value={view}
            onValueChange={(value) => go(value as View)}
          />
        </div>
      </div>

      <ActivitySheet activity={selected} onClose={() => setSelected(null)} />
      <ReceiveSheet open={receiving} onClose={() => setReceiving(false)} user={user} accounts={accounts} />
    </div>
  )
}

function ReceiveSheet({ open, onClose, user, accounts }: { open: boolean; onClose: () => void; user: User; accounts: Account[] }) {
  const [copied, setCopied] = useState<string | null>(null)

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      // Clipboard API chỉ có trong secure context; trên HTTP nội bộ dùng cách chọn văn bản truyền thống.
      const field = document.createElement('textarea')
      field.value = text
      field.setAttribute('readonly', '')
      field.className = 'fixed -left-[9999px]'
      document.body.append(field)
      field.select()
      const ok = document.execCommand('copy')
      field.remove()
      if (!ok) return
    }
    setCopied(text)
    window.setTimeout(() => setCopied(null), 1800)
  }

  return (
    <Sheet open={open} onOpenChange={(next) => !next && onClose()}>
      <SheetContent side="bottom" className="mx-auto max-w-[440px] gap-0 rounded-t-[32px] border-0 bg-background px-5 pb-[max(env(safe-area-inset-bottom),1.5rem)]">
        <div className="mx-auto mt-3 h-1.5 w-10 rounded-full bg-foreground/15" aria-hidden="true" />
        <SheetTitle className="mt-5 px-1 text-xl font-semibold tracking-tight">Nhận tiền</SheetTitle>
        <SheetDescription className="mt-1 px-1 text-sm">Gửi thông tin dưới đây cho người chuyển tiền.</SheetDescription>
        <div className="mt-5 flex flex-col gap-3">
          {accounts.map((account) => (
            <div key={account.id} className="rounded-[28px] bg-card p-5 shadow-xs ring-1 ring-border/60">
              <p className="text-[13px] text-muted-foreground">Chủ tài khoản</p>
              <p className="mt-0.5 font-semibold uppercase">{user.name}</p>
              <div className="mt-4 flex items-end justify-between gap-3 border-t border-border/70 pt-4">
                <div>
                  <p className="text-[13px] text-muted-foreground">Số tài khoản · {account.bank}</p>
                  <p className="mt-0.5 text-2xl font-semibold tracking-[0.1em] tabular-nums">{account.number}</p>
                </div>
                <Button variant="secondary" onClick={() => copy(account.number)} className="h-10 rounded-full px-4">
                  {copied === account.number ? <Check data-icon="inline-start" /> : <Copy data-icon="inline-start" />}
                  {copied === account.number ? 'Đã sao chép' : 'Sao chép'}
                </Button>
              </div>
            </div>
          ))}
        </div>
      </SheetContent>
    </Sheet>
  )
}
