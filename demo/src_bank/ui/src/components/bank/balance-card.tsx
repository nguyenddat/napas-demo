import { Clock3, Eye, EyeOff } from 'lucide-react'
import { NumberRoll } from '@/components/number-roll'
import { Button } from '@/components/ui/button'
import type { Account } from '@/lib/api'
import { money } from '@/lib/format'

export function BalanceCard({ account, holder, hidden, onToggle }: { account: Account; holder: string; hidden: boolean; onToggle: () => void }) {
  return (
    <article className="relative overflow-hidden rounded-[30px] bg-card px-5 pt-5 pb-4 shadow-[0_1px_2px_rgb(0_0_0/0.04),0_16px_40px_-20px_rgb(0_0_0/0.22)] ring-1 ring-border/60">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -top-20 -right-16 size-60 rounded-full bg-highlight/50 blur-3xl" />
        <div className="absolute top-10 right-28 size-28 rounded-full bg-tile-out/50 blur-3xl" />
        <div className="absolute -right-8 -bottom-24 size-48 rounded-full bg-primary/10 blur-3xl" />
      </div>
      <div className="relative">
        <div className="flex items-center justify-between">
          <p className="text-[13px] font-medium text-muted-foreground">Số dư khả dụng</p>
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggle}
            aria-label={hidden ? 'Hiện số dư' : 'Ẩn số dư'}
            aria-pressed={hidden}
            className="-mr-2 rounded-full text-muted-foreground hover:bg-black/5"
          >
            {hidden ? <EyeOff /> : <Eye />}
          </Button>
        </div>
        <p className="mt-1 flex h-12 items-baseline gap-2 text-[42px] leading-none font-semibold tracking-[-0.035em]">
          {hidden ? (
            <span className="tracking-[0.08em]" aria-label="Số dư đang ẩn">
              ••••••
            </span>
          ) : (
            <NumberRoll value={account.available} locales="vi-VN" format={{ maximumFractionDigits: 0 }} />
          )}
          <span className="text-[22px] font-medium tracking-normal text-muted-foreground">đ</span>
        </p>
        {account.held > 0 && !hidden && (
          <p className="mt-2 inline-flex items-center gap-1.5 text-[13px] text-warning-foreground">
            <Clock3 className="size-3.5" aria-hidden="true" />
            Đang tạm giữ {money(account.held)}
          </p>
        )}
        <div className="mt-6 flex items-end justify-between border-t border-foreground/8 pt-3.5">
          <div className="min-w-0">
            <p className="truncate text-[13px] font-medium uppercase">{holder}</p>
            <p className="mt-0.5 text-[15px] font-semibold tracking-[0.12em] tabular-nums">{account.number}</p>
          </div>
          <span className="rounded-full bg-foreground/5 px-2.5 py-1 text-xs font-semibold tracking-wider text-muted-foreground">{account.bank}</span>
        </div>
      </div>
    </article>
  )
}
