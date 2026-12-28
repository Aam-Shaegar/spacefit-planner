import { useEffect, useState } from "react"
import { Clipboard, RefreshCw } from "lucide-react"
import { api } from "./api"
import { date, price } from "./types"
import type { StaffAction } from "./Staff"
import type { Setup } from "./catalogTypes"

type Complex = { id: string; name: string; units: number; city: string; active: boolean }
type Trial = {
  id: string
  complexId: string
  startedAt: string
  stoppedAt: string | null
  standard: number
  widget: number
  expense: number | null
  benchmark: number | null
  targetPerArm: number
  windowDays: number
  uplift: number
  baseline: number
}
type Board = { complexes: Complex[]; trials: Trial[] }
type Group = {
  observed: number
  attended: number
  cancelled: number
  complaints: number
  minutes: number
}
type Analysis = {
  standard: Group
  widget: Group
  difference: {
    change: number
    lower: number
    upper: number
    incrementalCost: number | null
    cheaper: boolean | null
  } | null
}
type Props = {
  org: string
  setup: Setup
  run: StaffAction
  revision: string
  reload: () => Promise<void>
}
const root = "/admin/trials"
const amount = (n: number | null) => (n === null ? "" : (n / 100).toFixed(2))
const percent = (n: number) => (100 * n).toLocaleString("ru-RU", { maximumFractionDigits: 2 })

export function Pilot({ org, setup, run, revision, reload }: Props) {
  const { domains, channels } = setup.profile.organization
  const canMeasure = setup.email && !!channels.crm && setup.crm.includes(channels.crm)
  const internal = setup.profile.experience.booking.internal && setup.inboxReady
  const [board, set] = useState<Board>()
  const [selection, select] = useState("")
  const [confirmed, confirm] = useState(false)
  const [excluded, exclude] = useState(false)
  const [trial, choose] = useState("")
  const [report, show] = useState<Analysis>()
  const complexes = board?.complexes ?? []
  const complex = complexes.find((c) => c.id === selection) ?? complexes[0]
  const trials = board?.trials.filter((t) => t.complexId === complex?.id) ?? []
  const current = trials.find((t) => t.id === trial) ?? trials[0]
  const snippet =
    '<script src="' +
    location.origin +
    '/embed.js" data-org="' +
    org +
    '" data-complex="' +
    complex?.id +
    '"' +
    (excluded ? ' data-pilot="off"' : "") +
    "></script>"
  const refresh = async (complexId?: string, trialId?: string) => {
    const result = await api<Board>(root)
    const target = complexId || result.complexes[0]?.id
    const list = result.trials.filter((t) => t.complexId === target)
    const next = list.find((t) => t.id === trialId) ?? list[0]
    const metrics = next ? await api<Analysis>(root + "/" + next.id + "/analysis") : undefined
    show(metrics)
    choose(next?.id || "")
    select(target || "")
    set(result)
    confirm(false)
  }
  useEffect(() => {
    void run(() => refresh())
  }, [])
  if (!board) return null
  if (!complex) return <p>Сначала импортируйте квартиры.</p>
  const update = (operation: "start" | "stop" | "costs", data?: object) =>
    void run(async () => {
      if (operation === "start") await api(root, "POST", { complexId: complex.id, confirmed })
      else
        await api(root + "/" + current.id + "/" + operation, operation === "stop" ? "POST" : "PUT", data)
      await refresh(complex.id, operation === "start" ? undefined : current.id)
      return {
        start: "Набор участников начат",
        stop: "Набор остановлен. Продолжаем учитывать явки.",
        costs: "Расходы пилота сохранены",
      }[operation]
    })
  return (
    <>
      <div className="staff-row">
        <label>
          Жилой комплекс
          <select value={complex.id} onChange={(e) => void run(() => refresh(e.target.value))}>
            {complexes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} · {c.city}
              </option>
            ))}
          </select>
        </label>
        <span>
          {complex.active ? "Включён" : "Остановлен"} · В продаже {complex.units}
        </span>
        <button
          className={"link" + (complex.active ? " danger" : "")}
          onClick={() => {
            if (
              window.confirm(
                complex.active
                  ? "Скрыть комплекс в выдаче и закрыть набор в пилот? Виджет перестанет открываться."
                  : "Открыть доступ к актуальным предложениям комплекса?",
              )
            )
              void run(async () => {
                await api("/admin/complexes/" + complex.id, "PUT", {
                  expected: revision,
                  active: !complex.active,
                })
                await reload()
                await refresh(complex.id, current?.id)
                return complex.active ? "Показ комплекса остановлен" : "Показ комплекса возобновлён"
              })
          }}
        >
          {complex.active ? "Остановить показ ЖК" : "Включить показ ЖК"}
        </button>
        <button className="secondary" onClick={() => void run(() => refresh(complex.id, current?.id))}>
          <RefreshCw size={15} />
          Обновить отчёт
        </button>
      </div>
      <div className="staff-columns">
        <div className="staff-box">
          <h3>Установка виджета</h3>
          <p>
            Вставьте код на сайт компании. Подбор работает без пилота. Для участия в пилоте согласуйте
            использование локального хранилища с владельцем сайта.
          </p>
          <label className="check">
            <input type="checkbox" checked={excluded} onChange={(e) => exclude(e.target.checked)} />
            Исключить этот сайт из пилота
          </label>
          {excluded && (
            <p>Вставьте изменённый код на сайт. Этот вариант не использует идентификатор участника.</p>
          )}
          <textarea
            readOnly
            aria-label="Код виджета"
            rows={4}
            value={snippet}
            onFocus={(e) => e.target.select()}
          />
          <button
            className="secondary"
            onClick={() =>
              void run(async () => {
                await navigator.clipboard.writeText(snippet)
                return "Код скопирован"
              })
            }
          >
            <Clipboard size={16} />
            Копировать код
          </button>
          <p>
            {domains.length
              ? "Разрешены " + domains.join(", ")
              : "Добавьте разрешённые сайты в настройках."}
          </p>
        </div>
        <div className="staff-box">
          <h3>Пилот · явка по данным CRM</h3>
          <p>
            Случайно распределяем по 8 200 посетителей между обычным поиском и виджетом. Срок для первой
            явки каждого участника составляет 30 дней.
          </p>
          <p>
            Расчётная база 5 %. Минимальный полезный прирост +1 п. п. Учитываем посетителей без заявок.
          </p>
          {trials.some((t) => !t.stoppedAt) ? (
            <p>
              Идёт пилот. После заполнения обеих групп новые посетители увидят виджет без включения в
              выборку.
            </p>
          ) : !canMeasure ? (
            <>
              <p>
                {internal && "Покупатели могут записаться в отдел продаж без CRM. "}Для измерения явки
                подключите CRM и почту в настройках компании.
              </p>
              <button className="primary" disabled>
                Начать набор
              </button>
            </>
          ) : (
            <>
              <label className="check">
                <input type="checkbox" checked={confirmed} onChange={(e) => confirm(e.target.checked)} />
                Проверил запись, интеграцию и условия пилота с партнёром
              </label>
              <button
                disabled={!confirmed || !domains.length || !complex.active || !complex.units}
                className="primary"
                onClick={() => update("start")}
              >
                Начать набор
              </button>
            </>
          )}
        </div>
      </div>
      {current && report && (
        <>
          <div className="staff-row">
            <label>
              Набор с
              <select
                value={current.id}
                onChange={(e) => void run(() => refresh(complex.id, e.target.value))}
              >
                {trials.map((t) => (
                  <option key={t.id} value={t.id}>
                    {date(t.startedAt)} · {t.id.slice(0, 6)}
                  </option>
                ))}
              </select>
            </label>
            {current.stoppedAt ? (
              <span>Завершён {date(current.stoppedAt)}</span>
            ) : (
              <button
                className="link danger"
                onClick={() => {
                  if (window.confirm("Остановить новый набор? Возобновить этот пилот нельзя."))
                    update("stop")
                }}
              >
                Остановить набор
              </button>
            )}
          </div>
          <div className="staff-table">
            <table>
              <thead>
                <tr>
                  {[
                    "Поиск",
                    "В группе",
                    "Прошло 30 дней",
                    "Пришли",
                    "Явка",
                    "Отмены",
                    "Жалобы",
                    "Минуты менеджера",
                  ].map((name) => (
                    <th key={name}>{name}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(["standard", "widget"] as const).map((key) => {
                  const row = report[key]
                  return (
                    <tr key={key}>
                      <th>{key === "standard" ? "Обычный" : "Виджет"}</th>
                      <td>{current[key]}</td>
                      <td>{row.observed}</td>
                      <td>{row.attended}</td>
                      <td>{row.observed ? percent(row.attended / row.observed) + " %" : "—"}</td>
                      <td>{row.cancelled}</td>
                      <td>{row.complaints}</td>
                      <td>{row.minutes}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {report.difference ? (
            <div className="visit-summary">
              <strong>Разница явки {percent(report.difference.change)} п. п.</strong>
              <p>
                95 % интервал от {percent(report.difference.lower)} до {percent(report.difference.upper)}{" "}
                п. п. Полезный прирост от {percent(current.uplift)} п. п.
              </p>
              <p>
                {report.difference.incrementalCost === null
                  ? "Для оценки стоимости нужны положительный прирост и расходы."
                  : "Дополнительный просмотр обходится в " +
                    price(report.difference.incrementalCost / 100) +
                    (report.difference.cheaper ? " · дешевле текущего канала" : " · экономии нет")}
              </p>
            </div>
          ) : (
            <p>
              Пока недостаточно данных. Итоговое сравнение появится по истечении {current.windowDays}{" "}
              дней для всех {current.targetPerArm.toLocaleString("ru-RU")} участников каждой группы.
            </p>
          )}
          <form
            className="staff-box"
            key={current.id}
            onSubmit={(e) => {
              e.preventDefault()
              const form = new FormData(e.currentTarget)
              update("costs", {
                expense: Math.round(Number(form.get("expense")) * 100),
                benchmark: Math.round(Number(form.get("benchmark")) * 100),
              })
            }}
          >
            <div className="staff-columns">
              <label>
                Дополнительные расходы на весь пилот, ₽
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="10000000000"
                  name="expense"
                  required
                  defaultValue={amount(current.expense)}
                />
              </label>
              <label>
                Цена просмотра обычным способом, ₽
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="10000000000"
                  name="benchmark"
                  required
                  defaultValue={amount(current.benchmark)}
                />
              </label>
            </div>
            <button className="secondary">Сохранить расходы</button>
          </form>
        </>
      )}
    </>
  )
}
