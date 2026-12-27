import { useEffect, useState } from "react"
import { Activity } from "lucide-react"
import { api } from "./api"
import { date, price } from "./types"
import type { StaffAction } from "./Staff"

const queueName = {
  search: "Подбор",
  extract: "Распознавание",
  crm: "CRM",
  resync: "Сверка",
  import: "Импорт",
  purge: "Удаление",
  export: "Экспорт",
}
const sourceName = { scan: "Скан", photo: "Фото", pdf: "PDF" }
const lanes = { primary: "Основная", shadow: "Копия", canary: "Группа 5%", recheck: "Повтор" }
const retryName = { purge: "Удаление файлов", withdraw: "Отзыв из CRM", recheck: "Перепроверка плана" }
type Queue = {
  kind: keyof typeof queueName
  workers: number
  pending: number
  running: number
  scheduled: number
  ageSeconds: number
  delayP95Ms: number | null
  failed: number
  finished: number
}
type Requests = {
  operation: string
  requests: number
  p95UpperMs: number | null
  serverErrors: number
  clientErrors: number
}
type Inputs = {
  source: keyof typeof sourceName
  version: string
  lane: keyof typeof lanes
  inputs: number
  failed: number
  warnings: number
  p95Ms: number | null
  reviewed: number
  corrected: number
  referenceCount: number
  referenceWarnings: number
}
type Alert = { id: string; kind: keyof typeof retryName; failedAt: string; code: string }
type Data = {
  measuredAt: string
  signals: string[]
  queue: Queue[]
  endpoints: Requests[]
  models: Inputs[]
  incidents: Alert[]
  searches: { requests: number; answered: number; onTime: number; p95Ms: number | null }
  alertCrm: number
  statement: { period: string; operating: number; received: number; inputs: number } | null
}
const duration = (ms: number | null) => (ms === null ? "—" : ms.toLocaleString("ru-RU") + " мс")
const ratio = (a: number, b: number) =>
  b ? (a / b).toLocaleString("ru-RU", { style: "percent", maximumFractionDigits: 2 }) : "—"

export function Monitor({ run }: { run: StaffAction }) {
  const [data, set] = useState<Data>()
  async function load() {
    set(await api<Data>("/admin/monitor"))
  }
  useEffect(() => {
    void run(load)
  }, [])
  if (!data) return null
  const { searches, statement, endpoints } = data
  const total = endpoints.reduce((s, e) => s + e.requests, 0)
  const unavailable = endpoints.reduce((s, e) => s + e.serverErrors, 0)
  return (
    <>
      <div className="staff-row">
        <h3>
          <Activity size={19} />
          Состояние сервисов · {date(data.measuredAt)}
        </h3>
        <button className="secondary" onClick={() => void run(load)}>
          Обновить состояние
        </button>
      </div>
      {!!data.signals.length && (
        <div role="alert">
          {data.signals.map((row) => (
            <p key={row}>{row}</p>
          ))}
        </div>
      )}
      {data.incidents.map((item) => (
        <div className="staff-row" key={item.id}>
          <div className="staff-grow">
            <strong>
              {retryName[item.kind]} · {date(item.failedAt)}
            </strong>
            <span>
              {item.code} · {item.id}
            </span>
          </div>
          <button
            className="secondary"
            onClick={() =>
              void run(async () => {
                await api("/admin/incidents/" + item.id + "/retry", "POST")
                await load()
                return "Повтор поставлен в очередь под прежним номером"
              })
            }
          >
            Повторить {retryName[item.kind].toLowerCase()}
          </button>
        </div>
      ))}
      <h3>Поиск за 24 часа</h3>
      <div className="staff-stats">
        <div>
          <b>{searches.requests}</b>Всего запросов
        </div>
        <div>
          <b>{searches.answered}</b>С проверенной схемой
        </div>
        <div>
          <b>{ratio(searches.onTime, searches.answered)}</b>Первая схема за 5 с
        </div>
        <div>
          <b>{duration(searches.p95Ms)}</b>95-й процентиль
        </div>
      </div>
      <p className="small">
        Время от создания задания до записи первой подходящей схемы. Поиски без такой схемы исключены из
        расчёта времени.
      </p>
      <h3>Очереди</h3>
      <div className="staff-table" tabIndex={0}>
        <table>
          <thead>
            <tr>
              {[
                "Задача",
                "Потоки",
                "Ждут",
                "В работе",
                "По расписанию",
                "Ожидание",
                "Старт p95",
                "Готово",
                "Сбои",
              ].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.queue.map((q) => (
              <tr key={q.kind}>
                <th scope="row">{queueName[q.kind]}</th>
                <td>{q.workers}</td>
                <td>{q.pending}</td>
                <td>{q.running}</td>
                <td>{q.scheduled}</td>
                <td>{q.ageSeconds} с</td>
                <td>{duration(q.delayP95Ms)}</td>
                <td>{q.finished}</td>
                <td>{q.failed}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="small">
        Сигнал обработчиков за 45 с. Одни и те же потоки могут выполнять разные задачи. Ожидание
        отсчитывается с момента готовности старейшего задания. Итоги и время до старта приведены за
        сутки.
      </p>
      <h3>Распознавание за 7 дней</h3>
      {!data.models.length ? (
        <p>Нет обработанных документов.</p>
      ) : (
        <div className="staff-table" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {[
                  "Источник",
                  "Версия",
                  "Режим",
                  "Файлы",
                  "Сбои",
                  "Правки",
                  "Замечания",
                  "Ранее",
                  "p95",
                ].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.models.map((m) => (
                <tr key={m.source + "/" + m.version + "/" + m.lane}>
                  <td>{sourceName[m.source]}</td>
                  <td>{m.version}</td>
                  <td>{lanes[m.lane]}</td>
                  <td>{m.inputs}</td>
                  <td>{m.failed}</td>
                  <td>
                    {ratio(m.corrected, m.reviewed)} ({m.corrected}/{m.reviewed})
                  </td>
                  <td>{ratio(m.warnings, m.inputs)}</td>
                  <td>{ratio(m.referenceWarnings, m.referenceCount)}</td>
                  <td>{duration(m.p95Ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="small">
        Правки считаются по проверенным ответам. Доля предупреждений сравнивается с предыдущими 28 днями.
        Ложные подтверждения по независимым обмерам приведены в разделе «Модели».
      </p>
      <section className="staff-box">
        <h3>Последний расчёт затрат</h3>
        {statement ? (
          <>
            <strong>
              {statement.period.slice(0, 7)} · {price(statement.operating / 100)} затрат,{" "}
              {price(statement.received / 100)} поступлений
            </strong>
            <p>
              Новых планов {statement.inputs}.{" "}
              {statement.inputs
                ? "Общие затраты на один новый план " +
                  price(statement.operating / (statement.inputs * 100)) +
                  "."
                : ""}
            </p>
          </>
        ) : (
          <p>Заполните расходы и поступления за месяц в разделе «Расходы».</p>
        )}
      </section>
      <h3>Ответы API за сутки</h3>
      <p>
        Запросов {total}, с ошибкой сервера {unavailable} ({ratio(unavailable, total)}). Показана верхняя
        граница времени для 95% ответов. Месячная доступность оценивается по отдельным внешним пробам.
      </p>
      <div className="staff-table" tabIndex={0}>
        <table>
          <thead>
            <tr>
              <th>Метод и маршрут</th>
              <th>Всего</th>
              <th>4xx</th>
              <th>5xx</th>
              <th>p95</th>
            </tr>
          </thead>
          <tbody>
            {endpoints.map((row) => (
              <tr key={row.operation}>
                <td>{row.operation}</td>
                <td>{row.requests}</td>
                <td>{row.clientErrors}</td>
                <td>{row.serverErrors}</td>
                <td>{row.p95UpperMs === null ? "> 120 с" : duration(row.p95UpperMs)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
