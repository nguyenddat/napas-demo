import { useEffect, useState } from 'react'
import { Spinner } from '@/components/ui/spinner'
import { BankMark } from '@/components/bank/bank-mark'
import { CustomerHome } from '@/components/bank/customer-home'
import { LoginScreen } from '@/components/bank/login-screen'
import { OperatorClearing } from '@/components/bank/operator-clearing'
import { api, onUnauthorized, setCsrf, type Bank, type User } from '@/lib/api'

const FALLBACK_BANK: Bank = { code: 'BANK', name: 'Ngân hàng mô phỏng', counterparties: [], bank_names: {} }

export default function App() {
  const [bank, setBank] = useState<Bank>(FALLBACK_BANK)
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(true)
  const [notice, setNotice] = useState('')

  function enter(next: User) {
    setCsrf(next.csrf)
    setNotice('')
    setUser(next)
  }

  function leave(text = '') {
    setCsrf(null)
    setUser(null)
    setNotice(text)
  }

  useEffect(() => {
    onUnauthorized(() => leave('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.'))
    let stopped = false
    let timer: number
    async function refreshBank() {
      const data = await api<Bank>('bank').catch(() => null)
      if (stopped) return
      if (data) {
        setBank(data)
        document.title = data.name + ' · NAPAS'
      }
      timer = window.setTimeout(refreshBank, data?.counterparties.length ? 60_000 : 10_000)
    }
    void refreshBank()
    api<User>('session')
      .then(enter)
      .catch((error: Error) => leave(error.message === 'Vui lòng đăng nhập.' ? '' : error.message))
      .finally(() => setChecking(false))
    return () => {
      stopped = true
      window.clearTimeout(timer)
      onUnauthorized(null)
    }
  }, [])

  async function logout() {
    try {
      await api('logout', { method: 'POST' })
      leave('Đã đăng xuất.')
    } catch (error) {
      leave((error as Error).message)
    }
  }

  let screen
  if (checking) {
    screen = (
      <div className="flex min-h-dvh flex-col items-center justify-center gap-6 bg-primary text-primary-foreground">
        <BankMark code={bank.code} />
        <Spinner className="size-5 text-primary-foreground/70" />
      </div>
    )
  } else if (!user) {
    screen = <LoginScreen bank={bank} notice={notice} onLogin={enter} />
  } else if (user.role === 'OPERATOR') {
    screen = <OperatorClearing user={user} onLogout={logout} />
  } else {
    screen = <CustomerHome bank={bank} user={user} onLogout={logout} />
  }

  // Thiết kế cho màn hình điện thoại; trên màn hình rộng hiển thị trong khung có chiều rộng tương đương.
  return (
    <div data-theme={user?.username === '0392035115' ? 'coral' : undefined} className="min-h-dvh bg-muted sm:py-8">
      <div className="mx-auto min-h-dvh max-w-[440px] overflow-hidden bg-background sm:min-h-[calc(100dvh-4rem)] sm:rounded-[36px] sm:shadow-2xl sm:ring-1 sm:ring-border [&>*]:sm:min-h-[calc(100dvh-4rem)]">
        {screen}
      </div>
    </div>
  )
}
