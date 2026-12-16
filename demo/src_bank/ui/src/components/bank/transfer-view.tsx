import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { BadgeCheck, Check, ChevronLeft, ChevronRight, Landmark, ShieldCheck, Wallet } from 'lucide-react'
import { AmountField } from '@/components/amount-field'
import { CodeInput } from '@/components/code-input'
import { Input } from '@/components/input'
import { Steps } from '@/components/steps'
import { Button } from '@/components/ui/button'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { Spinner } from '@/components/ui/spinner'
import { StatusPill, fromTransfer, type Activity } from '@/components/bank/activity'
import { Feedback, type Message } from '@/components/bank/feedback'
import { SmsBanner } from '@/components/bank/sms-banner'
import { api, ApiError, type Account, type Bank, type Transfer, type User } from '@/lib/api'
import { initials, money } from '@/lib/format'
import { requestId } from '@/lib/request-id'
import { cn } from '@/lib/utils'

const ACCOUNT_PATTERN = /^[A-Za-z0-9-]{4,34}$/
const PRESETS = [100_000, 500_000, 1_000_000]
const STEPS = [{ label: 'Ngân hàng' }, { label: 'Người nhận' }, { label: 'Số tiền' }, { label: 'Xác thực' }]
const UNCERTAIN = '\nNếu chưa chắc lệnh đã được gửi, hãy kiểm tra Lịch sử trước khi thực hiện lại.'

type Recipient = { bank: string; number: string; name: string }
type Payload = { account_id: number; destination_bank: string; destination_number: string; recipient_name: string; amount: number; memo: string }
type Challenge = { id: string; requestId: string; payload: Payload }
type Issued = { challenge_id: string; expires_in: number; demo_code: string }
type Props = { bank: Bank; user: User; accounts: Account[]; onSent: () => Promise<void>; onDone: () => void }

export function TransferView({ bank, user, accounts, onSent, onDone }: Props) {
  const [step, setStep] = useState(0)
  const [forward, setForward] = useState(true)
  const [destinationBank, setDestinationBank] = useState('')
  const [number, setNumber] = useState('')
  const [checking, setChecking] = useState(false)
  const [lookupError, setLookupError] = useState<string | null>(null)
  const [recipient, setRecipient] = useState<Recipient | null>(null)
  const [selectedAccount, setSelectedAccount] = useState('')
  const [amount, setAmount] = useState<number | null>(null)
  const [memo, setMemo] = useState('')
  const [challenge, setChallenge] = useState<Challenge | null>(null)
  const [sms, setSms] = useState<{ text: string; code: string } | null>(null)
  const [otp, setOtp] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<Message | null>(null)
  const [sent, setSent] = useState<Transfer | null>(null)
  const current = useRef(0)
  const latest = useRef('')
  const intentKey = 'bank-demo-intent-' + user.id

  const accountId = accounts.some((account) => String(account.id) === selectedAccount) ? selectedAccount : String(accounts[0]?.id ?? '')
  const source = accounts.find((account) => String(account.id) === accountId)
  const accountNumber = number.trim()
  const overBalance = source !== undefined && amount !== null && amount > source.available
  const amountValid = amount !== null && Number.isInteger(amount) && amount > 0 && !overBalance

  function go(next: number) {
    setForward(next > current.current)
    current.current = next
    setStep(next)
    setMessage(null)
    // Rời bước xác thực thì bỏ mã đang chờ; quay lại sẽ phát mã mới cho nội dung mới.
    if (next < 3) {
      setChallenge(null)
      setSms(null)
      setOtp('')
    }
    window.scrollTo({ top: 0 })
  }

  function back() {
    if (busy) return
    if (current.current === 0) onDone()
    else go(current.current - 1)
  }

  // Bước 1: chọn ngân hàng nhận; đổi ngân hàng thì người nhận đã tra cứu không còn giá trị.
  function chooseBank(code: string) {
    if (code !== destinationBank) {
      setNumber('')
      setRecipient(null)
      setLookupError(null)
      latest.current = ''
    }
    setDestinationBank(code)
    go(1)
  }

  function changeNumber(value: string) {
    setNumber(value)
    setLookupError(null)
    latest.current = ''
    if (recipient && recipient.number !== value.trim()) setRecipient(null)
  }

  // Bước 2: Enter/✓ trên bàn phím hoặc rời ô nhập thì hỏi NAPAS; NAPAS định tuyến tới ngân hàng nhận để lấy tên chủ tài khoản.
  async function findRecipient(explicit: boolean) {
    const key = destinationBank + '|' + accountNumber
    if (current.current !== 1) return
    // Người nhận đã xác nhận: chỉ chuyển bước khi khách hàng chủ động bấm Enter/Tiếp tục.
    if (recipient && recipient.bank === destinationBank && recipient.number === accountNumber) return explicit ? go(2) : undefined
    if (latest.current === key) return
    if (!ACCOUNT_PATTERN.test(accountNumber)) {
      if (accountNumber && explicit) setLookupError('Số tài khoản gồm 4–34 chữ số hoặc chữ cái.')
      return
    }
    latest.current = key
    setChecking(true)
    setLookupError(null)
    try {
      const result = await api<{ account_name: string }>('recipient-lookup', {
        method: 'POST',
        body: JSON.stringify({ destination_bank: destinationBank, account_number: accountNumber }),
      })
      if (latest.current !== key) return
      setRecipient({ bank: destinationBank, number: accountNumber, name: result.account_name })
      // Cho khách hàng thấy tên người nhận một nhịp rồi mới sang bước nhập số tiền.
      window.setTimeout(() => {
        if (current.current === 1 && latest.current === key) go(2)
      }, 900)
    } catch (error) {
      if (latest.current !== key) return
      latest.current = ''
      setLookupError((error as Error).message)
    } finally {
      if (latest.current === key || latest.current === '') setChecking(false)
    }
  }

  function submitNumber(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void findRecipient(true)
  }

  // Bước 3: kiểm tra số tiền rồi xin mã OTP gắn với đúng nội dung lệnh.
  async function requestOtp() {
    setMessage(null)
    if (!recipient || !source) return
    if (amount === null || !Number.isInteger(amount) || amount <= 0) return setMessage({ tone: 'error', text: 'Vui lòng nhập số tiền hợp lệ.' })
    if (overBalance) return setMessage({ tone: 'error', text: 'Số dư khả dụng không đủ.' })
    const payload: Payload = {
      account_id: Number(accountId),
      destination_bank: recipient.bank,
      destination_number: recipient.number,
      recipient_name: recipient.name,
      amount,
      memo: memo.trim(),
    }
    // Cùng nội dung dùng lại cùng mã yêu cầu để ngân hàng chống gửi trùng khi mất kết nối.
    const fingerprint = JSON.stringify(payload)
    let intent: { fingerprint: string; request_id: string } | null
    try {
      intent = JSON.parse(sessionStorage.getItem(intentKey) ?? 'null')
    } catch {
      intent = null
    }
    setBusy(true)
    try {
      if (!intent || intent.fingerprint !== fingerprint) intent = { fingerprint, request_id: requestId() }
      sessionStorage.setItem(intentKey, JSON.stringify(intent))
      await issue({ id: '', requestId: intent.request_id, payload })
      go(3)
    } catch (error) {
      setMessage({ tone: 'error', text: (error as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function issue(next: Challenge) {
    const issued = await api<Issued>('transfers/otp', { method: 'POST', body: JSON.stringify({ ...next.payload, request_id: next.requestId }) })
    setChallenge({ ...next, id: issued.challenge_id })
    setOtp('')
    setSms({
      code: issued.demo_code,
      text:
        `Ma OTP xac nhan chuyen ${next.payload.amount.toLocaleString('vi-VN')} VND den ${next.payload.recipient_name} la ${issued.demo_code}. ` +
        `Ma co hieu luc ${Math.round(issued.expires_in / 60)} phut. Tuyet doi KHONG cung cap ma nay cho bat ky ai.`,
    })
  }

  // Bước 4: đủ 6 số thì gửi lệnh kèm mã; máy chủ kiểm tra mã, giữ chỗ tiền, ký và chuyển tới NAPAS.
  async function confirm(code: string): Promise<boolean> {
    if (!challenge) return false
    setMessage(null)
    setSms(null)
    try {
      const transfer = await api<Transfer>('transfers', {
        method: 'POST',
        body: JSON.stringify({ ...challenge.payload, request_id: challenge.requestId, challenge_id: challenge.id, otp: code }),
      })
      sessionStorage.removeItem(intentKey)
      onSent().catch(() => {})
      window.setTimeout(() => setSent(transfer), 900)
      return true
    } catch (error) {
      const failure = error as ApiError
      setMessage({ tone: 'error', text: failure.status === 410 || failure.status === 422 ? failure.message : failure.message + UNCERTAIN })
      return false
    }
  }

  const dismissSms = useCallback(() => setSms(null), [])

  function newTransfer() {
    setDestinationBank('')
    setNumber('')
    setRecipient(null)
    setLookupError(null)
    setAmount(null)
    setMemo('')
    setSent(null)
    latest.current = ''
    sessionStorage.removeItem(intentKey)
    go(0)
  }

  // Biên nhận theo dõi lệnh vừa gửi: NAPAS xử lý và ngân hàng chốt kết quả sau vài giây, không cần thao tác thêm.
  const pending = sent !== null && sent.status === 'RECEIVED' && !sent.payment_status
  useEffect(() => {
    if (!pending || !sent) return
    let tries = 0
    let timer = 0
    const poll = async () => {
      tries += 1
      const latest = await api<Transfer[]>('transfers')
        .then((items) => items.find((item) => item.id === sent.id))
        .catch(() => undefined)
      if (latest?.payment_status) {
        setSent(latest)
        onSent().catch(() => {})
      } else if (tries < 40) timer = window.setTimeout(poll, 1500)
    }
    timer = window.setTimeout(poll, 1000)
    return () => window.clearTimeout(timer)
  }, [pending, sent, onSent])

  if (sent) {
    return (
      <div className="flex min-h-dvh flex-col bg-background px-5 pt-[max(env(safe-area-inset-top),1.5rem)] pb-[max(env(safe-area-inset-bottom),1.5rem)]">
        <Receipt activity={fromTransfer(sent)} pending={pending} onNew={newTransfer} onDone={onDone} />
      </div>
    )
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background">
      <header className="sticky top-0 z-30 bg-background/85 px-5 pt-[max(env(safe-area-inset-top),0.75rem)] pb-4 backdrop-blur-xl">
        <div className="flex h-12 items-center gap-3">
          <Button variant="outline" size="icon-lg" onClick={back} aria-label={step === 0 ? 'Về trang chủ' : 'Quay lại'} className="size-11 rounded-full bg-card shadow-xs">
            <ChevronLeft />
          </Button>
          <h1 className="flex-1 text-center text-[17px] font-semibold">Chuyển tiền</h1>
          <span className="size-11" aria-hidden="true" />
        </div>
        <Steps className="mt-4" steps={STEPS} current={step} onStepClick={(index) => !busy && go(index)} />
      </header>

      <main
        key={step}
        className={cn(
          'flex flex-1 animate-in flex-col gap-4 px-5 pt-2 pb-[calc(max(env(safe-area-inset-bottom),1rem)+6rem)] duration-300 fade-in',
          forward ? 'slide-in-from-right-8' : 'slide-in-from-left-8',
        )}
      >
        {step === 0 && (
          <>
            <StepTitle title="Chuyển đến ngân hàng nào?" description="Chọn ngân hàng của người nhận." />
            {!bank.counterparties.length && (
              <p role="status" className="text-sm text-muted-foreground">Chưa có ngân hàng nhận. Danh sách sẽ tự cập nhật.</p>
            )}
            <ul role="list" aria-label="Ngân hàng nhận" className="overflow-hidden rounded-[28px] bg-card shadow-xs ring-1 ring-border/60">
              {bank.counterparties.map((code, index) => (
                <li key={code} className={cn(index > 0 && 'border-t border-border/70')}>
                  <button
                    type="button"
                    onClick={() => chooseBank(code)}
                    className="flex w-full items-center gap-3.5 px-4 py-4 text-left transition-colors hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:outline-none active:bg-muted"
                  >
                    <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-secondary text-primary" aria-hidden="true">
                      <Landmark className="size-5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block break-words font-semibold">{bank.bank_names?.[code] ?? code}</span>
                      <span className="block text-[13px] text-muted-foreground">{code} · Chuyển nhanh NAPAS 247</span>
                    </span>
                    {code === destinationBank ? (
                      <Check className="size-5 text-primary" aria-label="Đang chọn" />
                    ) : (
                      <ChevronRight className="size-5 text-muted-foreground" aria-hidden="true" />
                    )}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}

        {step === 1 && (
          <>
            <StepTitle title="Người nhận là ai?" description="Nhập số tài khoản, tên người nhận sẽ tự hiển thị." />
            <BankChip code={destinationBank} onChange={() => go(0)} />
            <form id="recipient-form" onSubmit={submitNumber} noValidate className="rounded-[28px] bg-card p-5 shadow-xs ring-1 ring-border/60">
              <Input
                size="lg"
                label="Số tài khoản"
                value={number}
                onValueChange={changeNumber}
                onBlur={() => void findRecipient(false)}
                autoFocus
                maxLength={34}
                inputMode="numeric"
                enterKeyHint="search"
                autoComplete="off"
                placeholder="Nhập số tài khoản"
                error={lookupError ?? undefined}
                readOnly={checking}
              />
              {recipient ? (
                <RecipientCard recipient={recipient} className="mt-4" />
              ) : checking ? (
                <div className="mt-4 flex items-center gap-2.5 rounded-2xl bg-muted px-3.5 py-3.5 text-sm text-muted-foreground" aria-live="polite">
                  <Spinner /> Đang tìm người nhận…
                </div>
              ) : null}
            </form>
          </>
        )}

        {step === 2 && recipient && (
          <>
            <StepTitle title="Chuyển bao nhiêu?" />
            <RecipientCard recipient={recipient} onChange={() => go(1)} className="bg-card shadow-xs ring-1 ring-border/60" />
            <SourceAccount accounts={accounts} accountId={accountId} source={source} onChange={setSelectedAccount} />
            <AmountField
              label="Số tiền"
              value={amount}
              onChange={setAmount}
              currency="VND"
              locale="vi-VN"
              decimals={0}
              symbol="đ"
              symbolPosition="suffix"
              balance={source?.available}
              presets={PRESETS}
              disabled={busy}
              className="[&>div:first-child]:rounded-[28px] [&>div:first-child]:bg-card [&>div:first-child]:shadow-xs"
            />
            <section className="rounded-[28px] bg-card p-5 shadow-xs ring-1 ring-border/60">
              <Input size="lg" label="Lời nhắn" value={memo} onValueChange={setMemo} maxLength={140} placeholder={user.name + ' chuyển tiền'} disabled={busy} />
            </section>
            <Feedback message={message} />
          </>
        )}

        {step === 3 && challenge && (
          <>
            <section className="relative overflow-hidden rounded-[30px] bg-card px-5 pt-6 pb-2 shadow-xs ring-1 ring-border/60">
              <div aria-hidden="true" className="pointer-events-none absolute -top-24 left-1/2 size-56 -translate-x-1/2 rounded-full bg-highlight/35 blur-3xl" />
              <div className="relative text-center">
                <p className="text-[13px] text-muted-foreground">Số tiền chuyển</p>
                <p className="mt-1 text-[34px] leading-tight font-semibold tracking-[-0.03em] tabular-nums">{money(challenge.payload.amount)}</p>
              </div>
              <dl className="relative mt-4">
                {[
                  ['Người nhận', challenge.payload.recipient_name],
                  ['Ngân hàng', challenge.payload.destination_bank],
                  ['Số tài khoản', challenge.payload.destination_number],
                  ['Lời nhắn', challenge.payload.memo || user.name + ' chuyển tiền'],
                  ['Phí giao dịch', 'Miễn phí'],
                ].map(([label, value]) => (
                  <div key={label} className="flex justify-between gap-6 border-t border-border/70 py-3 text-sm">
                    <dt className="shrink-0 text-muted-foreground">{label}</dt>
                    <dd className="min-w-0 text-right font-medium break-words">{value}</dd>
                  </div>
                ))}
              </dl>
            </section>
            <section className="flex flex-col items-center rounded-[28px] bg-card px-5 pt-5 pb-4 shadow-xs ring-1 ring-border/60">
              <span className="grid size-11 place-items-center rounded-full bg-secondary text-primary" aria-hidden="true">
                <ShieldCheck className="size-5" />
              </span>
              <p className="mt-3 text-center text-[15px] font-semibold">Nhập mã OTP</p>
              <p className="mt-1 mb-4 max-w-[30ch] text-center text-[13px] leading-relaxed text-pretty text-muted-foreground">
                Mã xác thực gồm 6 số đã được gửi tới số điện thoại đăng ký của bạn.
              </p>
              <CodeInput
                autoFocus
                label="Mã OTP"
                groups={[3, 3]}
                value={otp}
                onValueChange={setOtp}
                onComplete={confirm}
                onResend={() => issue(challenge)}
                resendAfter={30}
                className="text-center [&>div]:mx-auto [&>div]:w-fit"
              />
            </section>
            <Feedback message={message} />
          </>
        )}
      </main>

      {(step === 1 || step === 2) && (
        <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[440px] bg-linear-to-t from-background from-60% to-transparent px-5 pt-6 pb-[max(env(safe-area-inset-bottom),1rem)]">
          {step === 1 ? (
            <Button
              type="submit"
              form="recipient-form"
              size="lg"
              disabled={checking || !ACCOUNT_PATTERN.test(accountNumber)}
              className="h-14 w-full rounded-full text-base font-semibold shadow-lg shadow-primary/25"
            >
              {checking && <Spinner data-icon="inline-start" />}
              {checking ? 'Đang kiểm tra…' : 'Tiếp tục'}
            </Button>
          ) : (
            <Button
              size="lg"
              onClick={requestOtp}
              disabled={busy || !amountValid}
              className="h-14 w-full rounded-full text-base font-semibold shadow-lg shadow-primary/25"
            >
              {busy && <Spinner data-icon="inline-start" />}
              {busy ? 'Đang gửi mã…' : 'Tiếp tục'}
            </Button>
          )}
        </div>
      )}

      {sms && (
        <SmsBanner
          sender={bank.name}
          text={sms.text}
          onOpen={() => {
            setOtp(sms.code)
            setSms(null)
          }}
          onDismiss={dismissSms}
        />
      )}
    </div>
  )
}

function StepTitle({ title, description }: { title: string; description?: string }) {
  return (
    <div className="px-1 pt-1">
      <h2 className="text-[24px] font-semibold tracking-tight">{title}</h2>
      {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
    </div>
  )
}

function BankChip({ code, onChange }: { code: string; onChange: () => void }) {
  return (
    <div className="flex items-center gap-3 rounded-[24px] bg-card py-2.5 pr-2.5 pl-3 shadow-xs ring-1 ring-border/60">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary text-primary-foreground" aria-hidden="true">
        <Landmark className="size-4.5" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[12px] text-muted-foreground">Ngân hàng nhận</p>
        <p className="font-semibold tracking-wide">{code}</p>
      </div>
      <Button variant="ghost" onClick={onChange} className="h-9 rounded-full px-3.5 text-sm font-medium">
        Đổi
      </Button>
    </div>
  )
}

function RecipientCard({ recipient, onChange, className }: { recipient: Recipient; onChange?: () => void; className?: string }) {
  return (
    <div className={cn('flex animate-in items-center gap-3 rounded-[24px] bg-secondary px-3.5 py-3 duration-300 fade-in zoom-in-95', className)} aria-live="polite">
      <span className="grid size-11 shrink-0 place-items-center rounded-full bg-primary text-sm font-semibold text-primary-foreground" aria-hidden="true">
        {initials(recipient.name)}
      </span>
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-1.5 font-semibold tracking-wide">
          <span className="truncate">{recipient.name}</span>
          <BadgeCheck className="size-4 shrink-0 text-success-foreground" aria-label="Đã xác nhận" />
        </p>
        <p className="text-[13px] text-muted-foreground tabular-nums">
          {recipient.bank} · {recipient.number}
        </p>
      </div>
      {onChange && (
        <Button variant="ghost" onClick={onChange} className="h-9 rounded-full px-3.5 text-sm font-medium">
          Đổi
        </Button>
      )}
    </div>
  )
}

type SourceProps = { accounts: Account[]; accountId: string; source: Account | undefined; onChange: (id: string) => void }

function SourceAccount({ accounts, accountId, source, onChange }: SourceProps) {
  return (
    <section className="flex items-center gap-3.5 rounded-[24px] bg-card p-3.5 shadow-xs ring-1 ring-border/60">
      <span className="grid size-11 shrink-0 place-items-center rounded-2xl bg-primary text-primary-foreground" aria-hidden="true">
        <Wallet className="size-5" />
      </span>
      {accounts.length > 1 ? (
        <NativeSelect aria-label="Tài khoản nguồn" size="lg" value={accountId} onChange={(event) => onChange(event.target.value)} className="w-full">
          {accounts.map((account) => (
            <NativeSelectOption key={account.id} value={account.id}>
              {account.number} · {money(account.available)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      ) : (
        <>
          <div className="min-w-0 flex-1">
            <p className="text-[12px] text-muted-foreground">Từ tài khoản</p>
            <p className="font-semibold tracking-wide tabular-nums">{source?.number ?? '—'}</p>
          </div>
          <div className="text-right">
            <p className="text-[12px] text-muted-foreground">Khả dụng</p>
            <p className="font-semibold tabular-nums">{source ? money(source.available) : '—'}</p>
          </div>
        </>
      )}
    </section>
  )
}

function Receipt({ activity, pending, onNew, onDone }: { activity: Activity; pending: boolean; onNew: () => void; onDone: () => void }) {
  return (
    <div className="flex flex-col gap-4 pt-2">
      <section className="relative overflow-hidden rounded-[30px] bg-card px-5 pt-8 pb-6 text-center shadow-xs ring-1 ring-border/60">
        <div aria-hidden="true" className="pointer-events-none absolute -top-24 left-1/2 size-64 -translate-x-1/2 rounded-full bg-highlight/40 blur-3xl" />
        <div className="relative flex flex-col items-center">
          <span key={activity.label} className="animate-in duration-500 fade-in zoom-in-75">
            <StatusPill activity={activity} />
          </span>
          <p className="mt-5 text-[15px] text-muted-foreground">Chuyển tiền đến {activity.title}</p>
          <p className="mt-1 text-[38px] leading-tight font-semibold tracking-[-0.03em] tabular-nums">{money(activity.amount)}</p>
          <p className="mt-3 max-w-[32ch] text-[13px] leading-relaxed text-pretty text-muted-foreground">{activity.note}</p>
          {pending && (
            <p className="mt-3 flex items-center gap-2 text-[13px] text-muted-foreground" aria-live="polite">
              <Spinner /> Đang chờ xác nhận từ ngân hàng nhận…
            </p>
          )}
        </div>
      </section>
      <dl className="rounded-[28px] bg-card px-5 shadow-xs ring-1 ring-border/60">
        {activity.fields.map(([label, value], index) => (
          <div key={label} className={cn('flex justify-between gap-6 py-3.5 text-sm', index > 0 && 'border-t border-border/70')}>
            <dt className="shrink-0 text-muted-foreground">{label}</dt>
            <dd className={cn('min-w-0 text-right font-medium break-words', label === 'Mã giao dịch' && 'text-xs break-all text-muted-foreground')}>{value}</dd>
          </div>
        ))}
      </dl>
      <Button size="lg" onClick={onDone} className="h-14 rounded-full text-base font-semibold shadow-lg shadow-primary/25">
        Về trang chủ
      </Button>
      <Button size="lg" variant="ghost" onClick={onNew} className="h-12 rounded-full text-base">
        Giao dịch mới
      </Button>
    </div>
  )
}
