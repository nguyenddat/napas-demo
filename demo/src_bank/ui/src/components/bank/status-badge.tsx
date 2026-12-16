import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

const TONES: Record<string, string> = {
  ACCEPTED: 'bg-success text-success-foreground',
  SETTLED_LOCAL: 'bg-success text-success-foreground',
  REJECTED: 'bg-destructive/10 text-destructive',
}

export function StatusBadge({ state, children }: { state: string; children: React.ReactNode }) {
  return (
    <Badge className={cn('h-auto min-h-5 max-w-full py-1 text-left whitespace-normal', TONES[state] ?? 'bg-warning text-warning-foreground')}>{children}</Badge>
  )
}
