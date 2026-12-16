import { CircleAlert, CircleCheck, Info } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { cn } from '@/lib/utils'

export type Message = { tone: 'info' | 'success' | 'error'; text: string }

const STYLES = {
  info: { icon: Info, className: 'bg-secondary text-secondary-foreground' },
  success: { icon: CircleCheck, className: 'border-success-foreground/20 bg-success text-success-foreground' },
  error: { icon: CircleAlert, className: 'border-destructive/30 bg-destructive/5 text-destructive' },
}

export function Feedback({ message }: { message: Message | null }) {
  const Icon = message ? STYLES[message.tone].icon : null
  return (
    <div role="status" aria-live="polite">
      {message && (
        <Alert role="none" className={cn('rounded-2xl px-3.5 py-3', STYLES[message.tone].className)}>
          {Icon && <Icon />}
          <AlertDescription className="whitespace-pre-line text-current text-pretty">{message.text}</AlertDescription>
        </Alert>
      )}
    </div>
  )
}
