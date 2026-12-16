import { ArrowUpRight, LogOut } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { User } from '@/lib/api'
import { greeting, initials } from '@/lib/format'

export function TopBar({ user, onLogout }: { user: User; onLogout: () => void }) {
  return (
    <header className="flex items-center gap-3 px-5 pt-[max(env(safe-area-inset-top),1.25rem)] pb-4">
      <span className="relative grid size-10 shrink-0 place-items-center rounded-2xl bg-primary text-primary-foreground" aria-hidden="true">
        <span className="text-base font-bold">N</span>
        <ArrowUpRight className="absolute top-1 right-1 size-3 text-highlight" strokeWidth={3} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[13px] text-muted-foreground">{greeting()}</p>
        <p className="truncate text-base font-semibold tracking-tight">{user.name}</p>
      </div>
      <span
        className="grid size-11 shrink-0 place-items-center rounded-full bg-card text-sm font-semibold shadow-xs ring-1 ring-border"
        title={user.name}
        aria-hidden="true"
      >
        {initials(user.name)}
      </span>
      <Button variant="outline" size="icon-lg" onClick={onLogout} aria-label="Đăng xuất" className="size-11 rounded-full border-border bg-card shadow-xs">
        <LogOut />
      </Button>
    </header>
  )
}
