import { useCallback, useEffect, useState } from 'react'
import { ChevronRight, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { TopBar } from '@/components/bank/top-bar'
import { Feedback, type Message } from '@/components/bank/feedback'
import { StatusBadge } from '@/components/bank/status-badge'
import { api, type Batch, type BatchDetail, type User } from '@/lib/api'
import { dateTime, money, signedMoney } from '@/lib/format'
import { cn } from '@/lib/utils'

const BATCH_STATES: Record<string, string> = { CLEARED: 'Chờ quyết toán', SETTLED_LOCAL: 'Đã quyết toán' }

export function OperatorClearing({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [batches, setBatches] = useState<Batch[]>([])
  const [detail, setDetail] = useState<{ id: string; batch: BatchDetail } | null>(null)
  const [loadingId, setLoadingId] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [message, setMessage] = useState<Message | null>(null)

  const refresh = useCallback(async () => {
    const data = await api<{ batches: Batch[] }>('clearing')
    setBatches(data.batches)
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
      setMessage({ tone: 'info', text: 'Đã cập nhật báo cáo bù trừ.' })
    } catch (error) {
      setMessage({ tone: 'error', text: (error as Error).message })
    } finally {
      setRefreshing(false)
    }
  }

  async function showBatch(id: string) {
    if (detail?.id === id) return setDetail(null)
    setLoadingId(id)
    try {
      const data = await api<{ batch: BatchDetail }>('clearing?batch_id=' + encodeURIComponent(id))
      setDetail({ id, batch: data.batch })
    } catch (error) {
      setMessage({ tone: 'error', text: (error as Error).message })
    } finally {
      setLoadingId(null)
    }
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background">
      <TopBar user={user} onLogout={onLogout} />
      <main className="flex flex-1 flex-col gap-4 px-5 pb-[max(env(safe-area-inset-bottom),1.5rem)]">
        <section className="relative overflow-hidden rounded-[28px] bg-primary p-5 text-primary-foreground shadow-[0_12px_32px_-16px_rgb(0_0_0/0.35)]">
          <div aria-hidden="true" className="pointer-events-none absolute -top-16 -right-10 size-48 rounded-full bg-highlight/25 blur-3xl" />
          <div className="relative flex items-start justify-between gap-3">
            <div>
              <p className="text-[13px] font-medium text-primary-foreground/70">Báo cáo bù trừ</p>
              <h1 className="mt-1 text-xl font-semibold tracking-tight">Nghĩa vụ thanh toán</h1>
            </div>
            <Button
              variant="ghost"
              size="icon-lg"
              onClick={manualRefresh}
              disabled={refreshing}
              aria-label="Tải lại"
              className="shrink-0 rounded-full bg-white/10 text-primary-foreground hover:bg-white/20 hover:text-primary-foreground"
            >
              {refreshing ? <Spinner /> : <RefreshCw />}
            </Button>
          </div>
          <p className="relative mt-2 text-[13px] text-primary-foreground/75">Vị thế bù trừ theo từng kỳ của ngân hàng.</p>
        </section>
        <Feedback message={message} />
        {batches.length === 0 && (
          <p className="rounded-[28px] bg-card px-4 py-10 text-center text-sm text-muted-foreground ring-1 ring-border/70">Chưa có kỳ bù trừ nào.</p>
        )}
        {batches.map((batch) => {
          const { obligation } = batch
          const open = detail?.id === batch.id
          return (
            <article key={batch.id} className="rounded-[28px] bg-card p-5 shadow-xs ring-1 ring-border/70">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="font-semibold">
                    Kỳ {batch.cycle_number} · {batch.business_date.split('-').reverse().join('/')}
                  </h3>
                  <p className="text-xs text-muted-foreground">Chốt lúc {dateTime(batch.cutoff_at)}</p>
                </div>
                <StatusBadge state={batch.state}>{BATCH_STATES[batch.state] ?? batch.state}</StatusBadge>
              </div>
              <dl className="mt-4 grid grid-cols-2 gap-3 rounded-2xl bg-muted p-3 text-xs">
                <div>
                  <dt className="text-muted-foreground">Phải trả</dt>
                  <dd className="mt-0.5 font-medium tabular-nums">{money(obligation.payable)}</dd>
                  <dd className="text-muted-foreground">{obligation.sent_count} lệnh gửi</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">Phải nhận</dt>
                  <dd className="mt-0.5 font-medium tabular-nums">{money(obligation.receivable)}</dd>
                  <dd className="text-muted-foreground">{obligation.received_count} lệnh nhận</dd>
                </div>
                <div className="col-span-2 border-t pt-2.5">
                  <dt className="text-muted-foreground">Vị thế ròng</dt>
                  <dd
                    className={cn(
                      'mt-0.5 text-base font-semibold tabular-nums',
                      obligation.net < 0 ? 'text-destructive' : obligation.net > 0 && 'text-success-foreground',
                    )}
                  >
                    {signedMoney(obligation.net)}
                    <span className="ml-1.5 text-xs font-normal text-muted-foreground">
                      {obligation.net < 0 ? 'Phải trả ròng' : obligation.net > 0 ? 'Được nhận ròng' : 'Cân bằng'}
                    </span>
                  </dd>
                </div>
              </dl>
                            <Button variant="secondary" size="lg" onClick={() => showBatch(batch.id)} className="mt-3 h-10 w-full rounded-full" aria-expanded={open}>
                {loadingId === batch.id && <Spinner data-icon="inline-start" />}
                {open ? 'Ẩn giao dịch' : 'Xem giao dịch'}
                <ChevronRight data-icon="inline-end" className={cn('transition-transform', open && 'rotate-90')} />
              </Button>
              {open && detail && (
                <ul className="mt-3 divide-y border-t">
                  {detail.batch.transactions.map((item) => (
                    <li key={item.payment_id} className="py-3 text-xs">
                      <div className="flex items-center justify-between gap-3">
                        <span className="font-medium">
                          {item.direction === 'SENT' ? 'Gửi → ' : 'Nhận ← '}
                          {item.counterparty}
                        </span>
                        <span className={cn('font-semibold tabular-nums', item.direction === 'SENT' ? 'text-foreground' : 'text-success-foreground')}>
                          {item.direction === 'SENT' ? '−' : '+'}
                          {money(item.amount)}
                        </span>
                      </div>
                      <p className="mt-1 text-muted-foreground">Chấp nhận lúc {dateTime(item.accepted_at)}</p>
                      <p className="mt-0.5 font-mono text-[11px] break-all text-muted-foreground">Mã giao dịch: {item.payment_id}</p>
                    </li>
                  ))}
                </ul>
              )}
            </article>
          )
        })}
      </main>
    </div>
  )
}
