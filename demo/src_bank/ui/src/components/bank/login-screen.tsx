import { useState, type FormEvent } from 'react'
import { ArrowUpRight, CircleAlert, Info, LockKeyhole, UserRound, Wifi } from 'lucide-react'
import { Input } from '@/components/input'
import { PasswordInput } from '@/components/password-input'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { api, type Bank, type User } from '@/lib/api'
import { greeting } from '@/lib/format'

export function LoginScreen({ bank, notice, onLogin }: { bank: Bank; notice: string; onLogin: (user: User) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    if (!username.trim() || !password) return setError('Vui lòng nhập tên đăng nhập và mật khẩu.')
    setSubmitting(true)
    try {
      const user = await api<User>('login', { method: 'POST', body: JSON.stringify({ username, password }) })
      setPassword('')
      onLogin({ ...user, username: username.trim() })
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="relative flex min-h-dvh flex-col overflow-hidden bg-primary text-primary-foreground">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -top-40 -right-32 size-[26rem] rounded-full bg-white/[0.05]" />
        <div className="absolute top-52 -left-28 size-72 rounded-full bg-white/[0.035]" />
        <div className="absolute top-24 right-4 size-56 rounded-full bg-highlight/20 blur-3xl" />
      </div>

      <header className="relative flex items-center gap-2.5 px-6 pt-[max(env(safe-area-inset-top),1.25rem)]">
        <span className="relative grid size-10 place-items-center rounded-2xl bg-white/12 ring-1 ring-white/20" aria-hidden="true">
          <span className="text-lg font-bold">N</span>
          <ArrowUpRight className="absolute top-1.5 right-1.5 size-3 text-highlight" strokeWidth={3} />
        </span>
        <span className="text-sm font-bold tracking-[0.18em]">{bank.code}</span>
      </header>

      <section className="relative px-6 pt-9">
        <p className="text-[15px] text-primary-foreground/70">{greeting()}</p>
        <h1 className="mt-1 max-w-[16ch] text-[30px] leading-[1.15] font-semibold tracking-tight text-balance">{bank.name}</h1>
      </section>

      <div className="relative flex flex-1 items-center justify-center py-8" aria-hidden="true">
        <div className="absolute h-40 w-64 translate-x-8 translate-y-3 rotate-[8deg] rounded-[26px] bg-white/10 ring-1 ring-white/15" />
        <div className="relative flex h-40 w-64 -rotate-[4deg] flex-col justify-between overflow-hidden rounded-[26px] bg-gradient-to-br from-highlight via-[color-mix(in_oklch,var(--highlight),var(--primary)_35%)] to-[color-mix(in_oklch,var(--highlight),var(--primary)_80%)] p-5 text-highlight-foreground shadow-[0_24px_48px_-20px_rgb(0_0_0/0.55)]">
          <div className="absolute -top-10 -right-10 size-32 rounded-full bg-white/25 blur-2xl" />
          <div className="relative flex items-start justify-between">
            <span className="text-xs font-bold tracking-[0.2em]">{bank.code}</span>
            <Wifi className="size-5 rotate-90 opacity-70" />
          </div>
          <div className="relative">
            <div className="mb-3 h-7 w-9 rounded-md bg-[linear-gradient(135deg,rgb(255_255_255/0.75),rgb(255_255_255/0.3))] ring-1 ring-black/10" />
            <p className="text-sm font-semibold tracking-[0.25em] opacity-80">•••• •••• ••••</p>
          </div>
        </div>
      </div>

      <main className="relative rounded-t-[32px] bg-card px-6 pt-8 pb-[max(env(safe-area-inset-bottom),1.75rem)] text-foreground shadow-[0_-16px_40px_-16px_rgb(0_0_0/0.45)]">
        <h2 className="text-[22px] font-semibold tracking-tight">Đăng nhập</h2>
        <p className="mt-1 text-sm text-muted-foreground">Chào mừng quý khách quay trở lại.</p>

        <form className="mt-6 flex flex-col gap-4" onSubmit={submit} noValidate>
          <Input
            size="lg"
            name="username"
            label="Tên đăng nhập"
            leading={<UserRound />}
            placeholder="Nhập tên đăng nhập"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            maxLength={64}
            value={username}
            onValueChange={setUsername}
          />
          <PasswordInput
            size="lg"
            name="password"
            label="Mật khẩu"
            leading={<LockKeyhole />}
            placeholder="Nhập mật khẩu"
            maxLength={128}
            value={password}
            onValueChange={setPassword}
          />
          {error ? (
            <Alert variant="destructive" className="rounded-2xl border-destructive/25 bg-destructive/5 px-3.5 py-3">
              <CircleAlert />
              <AlertDescription className="text-pretty">{error}</AlertDescription>
            </Alert>
          ) : notice ? (
            <Alert role="status" className="rounded-2xl border-0 bg-secondary px-3.5 py-3 text-secondary-foreground">
              <Info />
              <AlertDescription className="text-pretty text-secondary-foreground">{notice}</AlertDescription>
            </Alert>
          ) : null}
          <Button type="submit" size="lg" disabled={submitting} className="mt-2 h-14 rounded-full text-base font-semibold shadow-lg shadow-primary/25">
            {submitting && <Spinner data-icon="inline-start" />}
            {submitting ? 'Đang đăng nhập…' : 'Đăng nhập'}
          </Button>
        </form>
        <p className="mt-6 text-center text-xs text-muted-foreground">© {new Date().getFullYear()} {bank.name}</p>
      </main>
    </div>
  )
}
