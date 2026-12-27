import { useEffect, useRef, useState } from "react"
import { ArrowUpRight, CircleCheck, RefreshCw } from "lucide-react"
import { api, message } from "./api"
import { date, price, uuid } from "./types"
import { Busy, Modal } from "./ui"

const state = {
  pending: "Ожидает оплаты",
  paid: "Оплата подтверждена",
  cancelled: "Платёж отменён",
  refunded: "Возврат подтверждён",
}
const operation = {
  purchase: "Покупка пакета",
  comparison: "Сравнение планов",
  refund: "Возврат пакета",
}
type Offer = { quantity: number; sku: string; amount: number; currency: "RUB" }
type Order = Offer & { id: string; createdAt: string; status: keyof typeof state }
type Balance = {
  offer: Offer | null
  orders: Order[]
  credits: number
  reserved: number
  entries: { kind: keyof typeof operation; units: number; occurredAt: string }[]
}
type Purchase = { order: Order; checkoutUrl: string | null }
export type Quote = {
  operation: string | null
  units: number
  credits: number
  reserved: number
  pending: string | null
}
export type Approval = { quote: Quote; decide: (accepted: boolean) => void }

export function ApproveComparison({ approval }: { approval: Approval }) {
  const close = () => approval.decide(false)
  const { credits, reserved } = approval.quote
  return (
    <Modal title="Сравнить свои планы" onClose={close}>
      <div className="form">
        <div className="visit-summary">
          <strong>Одно сравнение из пакета</strong>
          <span>
            Доступно {credits} · В работе {reserved}
          </span>
        </div>
        <p>
          Проверим все выбранные планы с этим набором мебели. Спишем одно сравнение, если для каждого
          плана найдём подходящую расстановку или докажем конфликт.
        </p>
        <p className="small">
          Если потребуется замер, расчёт прервётся или вывод останется неопределённым, резерв
          освободится. Повтор с теми же условиями бесплатный.
        </p>
        <button className="primary" onClick={() => approval.decide(true)}>
          Использовать сравнение
        </button>
        <button className="link" onClick={close}>
          Отмена
        </button>
      </div>
    </Modal>
  )
}

export function Wallet() {
  const [data, set] = useState<Balance>()
  const [busy, wait] = useState(false)
  const [error, warn] = useState("")
  const [accepted, approve] = useState(false)
  const attempt = useRef<string>("")
  const refresh = async () => {
    const result = await api<Balance>("/balance")
    set(result)
    approve(false)
  }
  const act = async (work: () => Promise<void>) => {
    if (busy) return
    wait(true)
    warn("")
    try {
      await work()
    } catch (error) {
      warn(message(error))
    } finally {
      wait(false)
    }
  }
  useEffect(() => {
    void act(refresh)
  }, [])
  const checkout = (pending?: Order) =>
    void act(async () => {
      if (!pending && (!accepted || !data?.offer)) return
      if (!attempt.current) attempt.current = uuid()
      const result = pending
        ? await api<Purchase>("/orders/" + pending.id + "/resume", "POST")
        : await api<Purchase>("/orders", "POST", data?.offer, undefined, attempt.current)
      if (result.checkoutUrl) {
        location.assign(result.checkoutUrl)
        return
      }
      attempt.current = ""
      await refresh()
    })
  if (!data && !error) return <Busy text="Проверяем баланс" />
  if (data && !data.offer && !data.orders.length && !data.entries.length) return null
  const offer = data?.offer
  const pending = data?.orders.find((item) => item.status === "pending")
  return (
    <div className="form">
      <div className="visit-summary">
        <strong>Сравнения файлов · {data?.credits ?? "—"}</strong>
        <span>В работе {data?.reserved ?? "—"} · Поиск по каталогу бесплатный</span>
      </div>
      {error && <p role="alert">{error}</p>}
      {data?.orders
        .filter((order, i) => i < 3 || order.status === "pending")
        .map((order) => (
          <div className="staff-row" key={order.id}>
            <div className="staff-grow">
              <strong className="receipt">
                {order.status === "paid" && <CircleCheck size={16} />} {state[order.status]}
              </strong>
              <span>
                {date(order.createdAt)} · {price(order.amount / 100)} · {order.quantity} шт.
              </span>
            </div>
            {order.status === "pending" && (
              <button className="link" disabled={busy} onClick={() => checkout(order)}>
                Продолжить оплату
              </button>
            )}
          </div>
        ))}
      {offer && !pending && (
        <>
          <label className="check">
            <input type="checkbox" checked={accepted} onChange={(e) => approve(e.target.checked)} />
            Покупаю пакет за {price(offer.amount / 100)} без подписки. Число сравнений в пакете —{" "}
            {offer.quantity}.
          </label>
          <button className="primary" disabled={!accepted || busy} onClick={() => checkout()}>
            Перейти к оплате · {price(offer.amount / 100)} <ArrowUpRight size={17} />
          </button>
        </>
      )}
      {data && !!data.entries.length && (
        <details>
          <summary>Операции с пакетом</summary>
          {data.entries.map((entry, i) => (
            <div className="staff-row" key={i}>
              <div className="staff-grow">
                <strong>{operation[entry.kind]}</strong>
                <span>{date(entry.occurredAt)}</span>
              </div>
              <b>
                {entry.units > 0 ? "+" : ""}
                {entry.units}
              </b>
            </div>
          ))}
        </details>
      )}
      <button className="link" disabled={busy} onClick={() => void act(refresh)}>
        <RefreshCw size={15} />
        Обновить баланс
      </button>
    </div>
  )
}
