export type Role = 'CUSTOMER' | 'OPERATOR'
export type Bank = { code: string; name: string; counterparties: string[]; bank_names: Record<string, string> }
export type User = { id: number; username?: string; name: string; bank: string; csrf: string; role: Role }
export type Account = { id: number; bank: string; number: string; available: number; balance: number; held: number }
export type Transfer = {
  id: string
  amount: number
  recipient_name: string
  status: string
  payment_status: string | null
  destination_bank: string
  destination_number: string
  created_at: string
  detail: string
  memo: string
  receipt_id: string | null
  payment_id: string | null
}
export type Incoming = {
  payment_id: string
  source_bank: string
  source_number: string
  debtor_name: string | null
  destination_number: string
  amount: number
  memo: string
  status: string
  reason: string | null
  created_at: string
}
export type Obligation = { payable: number; receivable: number; net: number; sent_count: number; received_count: number }
export type Batch = { id: string; business_date: string; cycle_number: number; state: string; cutoff_at: string; obligation: Obligation }
export type BatchTransaction = { direction: 'SENT' | 'RECEIVED'; amount: number; counterparty: string; accepted_at: string; payment_id: string }
export type BatchDetail = { business_date: string; cycle_number: number; transactions: BatchTransaction[] }

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

let csrfToken: string | null = null
let unauthorizedHandler: (() => void) | null = null

export function setCsrf(token: string | null) {
  csrfToken = token
}

export function onUnauthorized(handler: (() => void) | null) {
  unauthorizedHandler = handler
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch('api/' + path, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...(csrfToken ? { 'X-CSRF-Token': csrfToken } : {}), ...options.headers },
    })
  } catch {
    throw new ApiError('Không kết nối được hệ thống ngân hàng. Kiểm tra mạng và thử lại.', 0)
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401) unauthorizedHandler?.()
    const detail = (data as { detail?: unknown } | null)?.detail
    throw new ApiError(typeof detail === 'string' ? detail : 'Dữ liệu không hợp lệ. Kiểm tra các trường và thử lại.', response.status)
  }
  return data as T
}
