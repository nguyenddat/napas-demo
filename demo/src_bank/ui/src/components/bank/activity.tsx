import { ArrowDownLeft, ArrowUpRight, CircleCheck, Clock3, X, XCircle } from 'lucide-react'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import type { Incoming, Transfer } from '@/lib/api'
import { clock, dateTime, dayLabel, money, shortDay } from '@/lib/format'
import { cn } from '@/lib/utils'

// Trạng thái hiển thị cho khách hàng. RECEIVED/UNKNOWN/SUBMITTING vẫn là "đang xử lý": tiền chỉ tạm giữ, chưa phải chuyển thành công.
type Tone = 'done' | 'pending' | 'failed'
const OUTGOING: Record<string, { label: string; tone: Tone; note: string }> = {
  ACCEPTED: { label: 'Thành công', tone: 'done', note: 'Người nhận đã được ghi có.' },
  REJECTED: { label: 'Không thành công', tone: 'failed', note: 'Giao dịch không thực hiện được. Số tiền tạm giữ đã được hoàn lại tài khoản.' },
  RECEIVED: { label: 'Đang xử lý', tone: 'pending', note: 'Số tiền đang được tạm giữ cho đến khi có kết quả cuối cùng.' },
  SUBMITTING: { label: 'Đang xử lý', tone: 'pending', note: 'Số tiền đang được tạm giữ cho đến khi có kết quả cuối cùng.' },
  UNKNOWN: { label: 'Đang xác minh', tone: 'pending', note: 'Ngân hàng đang xác minh kết quả. Số tiền được tạm giữ, vui lòng không thực hiện lại giao dịch.' },
}

export type Activity = {
  key: string
  direction: 'out' | 'in'
  title: string
  subtitle: string
  amount: number
  time: string
  label: string
  tone: Tone
  note: string
  fields: [string, string][]
}

export function fromTransfer(transfer: Transfer): Activity {
  const state = OUTGOING[transfer.payment_status || transfer.status] ?? OUTGOING.UNKNOWN
  const fields: [string, string][] = [
    ['Người nhận', transfer.recipient_name],
    ['Ngân hàng', transfer.destination_bank],
    ['Số tài khoản', transfer.destination_number],
    ['Thời gian', dateTime(transfer.created_at)],
  ]
  if (transfer.memo) fields.push(['Nội dung', transfer.memo])
  fields.push(['Mã giao dịch', transfer.payment_id ?? transfer.id])
  return {
    key: 'out-' + transfer.id,
    direction: 'out',
    title: transfer.recipient_name,
    subtitle: transfer.destination_bank,
    amount: transfer.amount,
    time: transfer.created_at,
    ...state,
    fields,
  }
}

export function fromIncoming(credit: Incoming): Activity {
  const accepted = credit.status === 'ACCEPTED'
  const sender = credit.debtor_name || credit.source_number
  const fields: [string, string][] = [
    ['Người chuyển', sender],
    ['Ngân hàng', credit.source_bank],
    ['Từ tài khoản', credit.source_number],
    ['Đến tài khoản', credit.destination_number],
    ['Thời gian', dateTime(credit.created_at)],
  ]
  if (credit.memo) fields.push(['Nội dung', credit.memo])
  fields.push(['Mã giao dịch', credit.payment_id])
  return {
    key: 'in-' + credit.payment_id,
    direction: 'in',
    title: sender,
    subtitle: credit.source_bank,
    amount: credit.amount,
    time: credit.created_at,
    label: accepted ? 'Thành công' : 'Không thành công',
    tone: accepted ? 'done' : 'failed',
    note: accepted ? 'Tiền đã vào tài khoản của quý khách.' : 'Giao dịch đến không được ghi có.',
    fields,
  }
}

function ActivityIcon({ activity, large = false }: { activity: Activity; large?: boolean }) {
  const Icon = activity.tone === 'failed' ? X : activity.direction === 'out' ? ArrowUpRight : ArrowDownLeft
  return (
    <span
      className={cn(
        'grid shrink-0 place-items-center',
        large ? 'size-16 rounded-[22px] [&_svg]:size-7' : 'size-11 rounded-[14px] [&_svg]:size-5',
        activity.tone === 'failed'
          ? 'bg-destructive/10 text-destructive'
          : activity.direction === 'out'
            ? 'bg-tile-out text-tile-out-foreground'
            : 'bg-highlight text-highlight-foreground',
      )}
      aria-hidden="true"
    >
      <Icon strokeWidth={2.25} />
    </span>
  )
}

function Amount({ activity, className }: { activity: Activity; className?: string }) {
  return (
    <span
      className={cn(
        'font-semibold whitespace-nowrap tabular-nums',
        activity.tone === 'failed' ? 'text-muted-foreground line-through decoration-1' : activity.direction === 'in' && 'text-success-foreground',
        className,
      )}
    >
      {activity.direction === 'out' ? '−' : '+'}
      {money(activity.amount)}
    </span>
  )
}

export function ActivityRow({ activity, onOpen, showDay = true }: { activity: Activity; onOpen: (activity: Activity) => void; showDay?: boolean }) {
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(activity)}
        className="-mx-2 flex w-[calc(100%+1rem)] items-center gap-3.5 rounded-2xl px-2 py-2.5 text-left transition-colors hover:bg-muted/70 focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none active:bg-muted"
      >
        <ActivityIcon activity={activity} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-medium">{activity.title}</span>
          <span className="mt-0.5 block truncate text-[13px] text-muted-foreground">
            {activity.tone === 'pending' ? (
              <span className="font-medium text-warning-foreground">{activity.label}</span>
            ) : activity.tone === 'failed' ? (
              <span className="font-medium text-destructive">{activity.label}</span>
            ) : (
              activity.subtitle
            )}
            {' · '}
            {showDay ? shortDay(activity.time) + ' ' : ''}
            {clock(activity.time)}
          </span>
        </span>
        <Amount activity={activity} className="shrink-0 text-[15px]" />
      </button>
    </li>
  )
}

export function ActivityList({ items, empty, onOpen }: { items: Activity[]; empty: string; onOpen: (activity: Activity) => void }) {
  if (items.length === 0) return <EmptyState text={empty} />
  return (
    <ul className="flex flex-col">
      {items.map((activity) => (
        <ActivityRow key={activity.key} activity={activity} onOpen={onOpen} />
      ))}
    </ul>
  )
}

export function GroupedActivityList({ items, empty, onOpen }: { items: Activity[]; empty: string; onOpen: (activity: Activity) => void }) {
  if (items.length === 0) return <EmptyState text={empty} />
  const groups: { day: string; items: Activity[] }[] = []
  for (const activity of items) {
    const day = dayLabel(activity.time)
    if (groups.at(-1)?.day !== day) groups.push({ day, items: [] })
    groups.at(-1)!.items.push(activity)
  }
  return (
    <div className="flex flex-col gap-4">
      {groups.map((group) => (
        <section key={group.day} className="rounded-[28px] bg-card px-5 pt-4 pb-2 shadow-xs ring-1 ring-border/60">
          <h3 className="mb-1 text-[13px] font-semibold text-muted-foreground first-letter:uppercase">{group.day}</h3>
          <ul className="flex flex-col">
            {group.items.map((activity) => (
              <ActivityRow key={activity.key} activity={activity} onOpen={onOpen} showDay={false} />
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center gap-3 py-10 text-center">
      <span className="grid size-14 place-items-center rounded-full bg-muted text-muted-foreground" aria-hidden="true">
        <Clock3 className="size-6" />
      </span>
      <p className="text-sm text-muted-foreground">{text}</p>
    </div>
  )
}

const TONE_STYLE: Record<Tone, { icon: typeof CircleCheck; className: string }> = {
  done: { icon: CircleCheck, className: 'bg-success text-success-foreground' },
  pending: { icon: Clock3, className: 'bg-warning text-warning-foreground' },
  failed: { icon: XCircle, className: 'bg-destructive/10 text-destructive' },
}

export function StatusPill({ activity }: { activity: Pick<Activity, 'label' | 'tone'> }) {
  const { icon: Icon, className } = TONE_STYLE[activity.tone]
  return (
    <span className={cn('inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-[13px] font-medium', className)}>
      <Icon className="size-4" aria-hidden="true" />
      {activity.label}
    </span>
  )
}

export function ActivitySheet({ activity, onClose }: { activity: Activity | null; onClose: () => void }) {
  return (
    <Sheet open={activity !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent
        side="bottom"
        className="mx-auto max-h-[90dvh] max-w-[440px] gap-0 overflow-y-auto rounded-t-[32px] border-0 bg-background px-5 pb-[max(env(safe-area-inset-bottom),1.5rem)]"
      >
        {activity && (
          <>
            <div className="mx-auto mt-3 h-1.5 w-10 rounded-full bg-foreground/15" aria-hidden="true" />
            <div className="mt-5 flex flex-col items-center rounded-[28px] bg-card px-5 pt-7 pb-6 text-center shadow-xs ring-1 ring-border/60">
              <ActivityIcon activity={activity} large />
              <SheetTitle className="mt-4 text-[15px] font-medium text-muted-foreground">
                {activity.direction === 'out' ? 'Chuyển tiền đến' : 'Nhận tiền từ'} {activity.title}
              </SheetTitle>
              <Amount activity={activity} className="mt-1.5 text-[34px] leading-tight font-semibold tracking-[-0.02em]" />
              <div className="mt-3">
                <StatusPill activity={activity} />
              </div>
              <SheetDescription className="mt-3 max-w-[30ch] text-[13px] leading-relaxed text-pretty">{activity.note}</SheetDescription>
            </div>
            <dl className="mt-3 rounded-[28px] bg-card px-5 shadow-xs ring-1 ring-border/60">
              {activity.fields.map(([label, value], index) => (
                <div key={label} className={cn('flex justify-between gap-6 py-3.5 text-sm', index > 0 && 'border-t border-border/70')}>
                  <dt className="shrink-0 text-muted-foreground">{label}</dt>
                  <dd className={cn('min-w-0 text-right font-medium break-words', label === 'Mã giao dịch' && 'text-xs break-all text-muted-foreground')}>{value}</dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
