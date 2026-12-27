import { useEffect, useState } from "react"
import { api } from "./api"
import type { StaffAction } from "./Staff"
import { price } from "./types"

const labels = {
  compute: "Вычисления",
  storage: "Хранение",
  review: "Ручная проверка",
  support: "Поддержка",
  received: "Поступления от застройщика",
}
type Contract = {
  period: string
  tariff: string
  onboarding: number
  complexMonth: number
  complexes: string[]
}
type Amounts = Record<keyof typeof labels, number>
type Statement = Contract & Amounts
type Billing = Contract & {
  planLimit: number
  processed: number
  reserved: number
  searches: number
  statements: Statement[]
}
const endpoint = "/admin/billing"
const sum = (plan: Contract) => plan.onboarding + plan.complexMonth * plan.complexes.length
const cost = (s: Amounts) => s.compute + s.storage + s.review + s.support
const rub = (n: number) => price(n / 100)

export function Monthly({ run }: { run: StaffAction }) {
  const [data, set] = useState<Billing>()
  const [amounts, fill] = useState<Amounts>({
    compute: 0,
    storage: 0,
    review: 0,
    support: 0,
    received: 0,
  })
  const [signed, confirm] = useState(false)
  const load = async () => {
    set(await api<Billing>(endpoint))
    confirm(false)
  }
  useEffect(() => {
    void run(load)
  }, [])
  if (!data) return null
  const closed = data.statements.find((row) => row.period === data.period)
  const plan = closed || data
  return (
    <>
      <div className="staff-row">
        <h3>
          {plan.tariff} · {data.period.slice(0, 7)}
        </h3>
        <button className="secondary" onClick={() => void run(load)}>
          Обновить показатели
        </button>
      </div>
      <div className="staff-stats">
        <div>
          <b>{data.complexes.length}</b>Активных ЖК
        </div>
        <div>
          <b>
            {data.processed} / {data.planLimit}
          </b>
          Новых планов
        </div>
        <div>
          <b>{data.reserved}</b>В обработке
        </div>
        <div>
          <b>{data.searches}</b>Поисков в каталоге
        </div>
      </div>
      <div className="visit-summary">
        <strong>
          {closed ? "Зафиксировано" : "Расчёт за текущий месяц"} · {rub(sum(plan))}
        </strong>
        <span>
          Подключение {rub(plan.onboarding)} · {plan.complexes.length} ЖК × {rub(plan.complexMonth)}
        </span>
        <span>{plan.complexes.join(", ") || "Активных комплексов нет"}</span>
      </div>
      {!closed && (
        <form
          className="staff-box"
          onSubmit={(e) => {
            e.preventDefault()
            const { period, tariff, complexes, onboarding, complexMonth } = data
            void run(async () => {
              await api(endpoint, "POST", {
                period,
                tariff,
                complexes,
                onboarding,
                complexMonth,
                ...amounts,
              })
              await load()
              return "Отчёт зафиксирован"
            })
          }}
        >
          <h3>Фактические суммы по каталогу</h3>
          <p>
            Внесите итоговые расходы и поступления за месяц по данным учёта. Платежи частных
            пользователей сюда не входят.
          </p>
          <div className="staff-columns">
            {(Object.keys(labels) as Array<keyof Amounts>).map((key) => (
              <label key={key}>
                {labels[key]}, ₽
                <input
                  min={0}
                  step="0.01"
                  max={1e12}
                  type="number"
                  required
                  onChange={(e) => {
                    fill({ ...amounts, [key]: Math.round(Number(e.target.value) * 100) })
                    confirm(false)
                  }}
                />
              </label>
            ))}
          </div>
          <p>
            Расходы {rub(cost(amounts))} · Остаток после затрат {rub(amounts.received - cost(amounts))}
          </p>
          <label className="check">
            <input type="checkbox" checked={signed} onChange={(e) => confirm(e.target.checked)} />
            Сверил состав ЖК, тариф и фактические данные. Исправить закрытый отчёт нельзя.
          </label>
          <button className="primary" disabled={!signed}>
            Зафиксировать отчёт
          </button>
        </form>
      )}
      {data.statements.map((row) => (
        <details key={row.period} className="staff-box" open={row.period === data.period}>
          <summary>
            {row.period.slice(0, 7)} · Остаток после затрат {rub(row.received - cost(row))}
          </summary>
          <p>
            {row.tariff} · По тарифу {rub(sum(row))} · Внесено {rub(row.received)} · Затраты{" "}
            {rub(cost(row))}
          </p>
          <p>
            Вычисления {rub(row.compute)} · Хранение {rub(row.storage)} · Проверка {rub(row.review)} ·
            Поддержка {rub(row.support)}
          </p>
        </details>
      ))}
    </>
  )
}
