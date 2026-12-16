import { useEffect } from 'react'
import { MessageCircle } from 'lucide-react'

type Props = { sender: string; text: string; onOpen: () => void; onDismiss: () => void }

// Thông báo tin nhắn kiểu iPhone: demo chưa có SMS thật nên mã OTP đến qua "tin nhắn" hiển thị trên chính thiết bị.
export function SmsBanner({ sender, text, onOpen, onDismiss }: Props) {
  useEffect(() => {
    const timer = window.setTimeout(onDismiss, 15000)
    return () => window.clearTimeout(timer)
  }, [onDismiss])

  return (
    <div className="pointer-events-none fixed inset-x-0 top-0 z-50 mx-auto max-w-[440px] px-2.5 pt-[max(env(safe-area-inset-top),0.625rem)]">
      <button
        type="button"
        onClick={onOpen}
        className="pointer-events-auto flex w-full animate-in items-start gap-3 rounded-[22px] bg-card/85 p-3 text-left shadow-[0_12px_40px_-12px_rgb(0_0_0/0.35)] ring-1 ring-border/60 backdrop-blur-2xl duration-500 fade-in slide-in-from-top-6 focus-visible:ring-3 focus-visible:ring-ring/40 focus-visible:outline-none"
      >
        <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-[#34c759] text-white" aria-hidden="true">
          <MessageCircle className="size-5 fill-white" strokeWidth={0} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline justify-between gap-2">
            <span className="truncate text-[14px] font-semibold">{sender}</span>
            <span className="shrink-0 text-[12px] text-muted-foreground">bây giờ</span>
          </span>
          <span className="mt-0.5 line-clamp-3 block text-[13.5px] leading-snug">{text}</span>
        </span>
      </button>
    </div>
  )
}
