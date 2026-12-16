const number = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 })

export const amount = (value: number) => number.format(value)
export const money = (value: number) => number.format(value) + ' đ'
export const signedMoney = (value: number) => (value > 0 ? '+' : value < 0 ? '−' : '') + money(Math.abs(value))
export const dateTime = (value: string) => new Date(value).toLocaleString('vi-VN')

export function initials(name: string) {
  const words = name.trim().split(/\s+/)
  return ((words[0]?.[0] ?? '') + (words.length > 1 ? (words.at(-1)?.[0] ?? '') : '')).toUpperCase()
}

export function greeting(date = new Date()) {
  const hour = date.getHours()
  if (hour < 11) return 'Chào buổi sáng'
  if (hour < 13) return 'Chào buổi trưa'
  if (hour < 18) return 'Chào buổi chiều'
  return 'Chào buổi tối'
}

export function dayLabel(value: string) {
  const date = new Date(value)
  const today = new Date()
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  if (date.toDateString() === today.toDateString()) return 'Hôm nay'
  if (date.toDateString() === yesterday.toDateString()) return 'Hôm qua'
  return date.toLocaleDateString('vi-VN', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric' })
}

export const clock = (value: string) => new Date(value).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })

export function shortDay(value: string) {
  const label = dayLabel(value)
  return label === 'Hôm nay' || label === 'Hôm qua' ? label : new Date(value).toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' })
}
