import { ArrowUpRight } from 'lucide-react'
import { cn } from '@/lib/utils'

export function BankMark({ code, className }: { code: string; className?: string }) {
  return (
    <div className={cn('flex items-center gap-2.5', className)}>
      <span className="relative grid size-10 place-items-center rounded-2xl bg-white/12 ring-1 ring-white/20 backdrop-blur-sm" aria-hidden="true">
        <span className="text-lg font-bold tracking-tight">N</span>
        <ArrowUpRight className="absolute top-1.5 right-1.5 size-3 text-highlight" strokeWidth={3} />
      </span>
      <span className="text-sm font-bold tracking-[0.18em]">{code}</span>
    </div>
  )
}
