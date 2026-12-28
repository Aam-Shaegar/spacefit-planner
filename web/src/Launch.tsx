import { useState, type RefObject } from "react"
import { ClipboardCheck, Download, Save, UsersRound } from "lucide-react"
import { api, download } from "./api"
import { roleNames, type Board, type Change } from "./catalogTypes"
import type { Tab } from "./Catalog"
import type { StaffAction } from "./Staff"
import { date } from "./types"
import "./launch.css"

const environments = {
  development: "Демонстрационная среда",
  staging: "Испытательная среда",
  production: "Рабочая среда",
}
const duties = [
  ["operations", "Эксплуатация", "Обновления, копии и восстановление"],
  ["support", "Поддержка покупателей", "Обращения и спорные размеры"],
  ["withdrawal", "Остановка публикаций", "Снятие ошибочного плана и пересчёт"],
] as const
const checks = [
  ["stock", "Сверили цены и наличие", "Сравните предложения с исходным каталогом."],
  ["visits", "Проверили доставку заявки", "Отправьте тестовую заявку и проверьте её у менеджера."],
  ["disputes", "Определили порядок обмера", "Определите, кто делает замер и когда план можно вернуть."],
  ["recovery", "Проверили восстановление", "Восстановите копию в отдельной среде и проверьте доступ."],
] as const
type Check = (typeof checks)[number][0]
type Duty = (typeof duties)[number][0]
type Review = Record<Check, boolean> & Record<Duty, string | null>
export type LaunchStatus = {
  context: {
    version: number
    settingsVersion: number
    stockVersion: number
    catalogRevision: string
    environment: keyof typeof environments
  }
  review: Review
  recheck: Check[]
  updatedAt: string | null
  canCheckStock: boolean
  acceptsVisits: boolean
}
function note(status: LaunchStatus, key: Check) {
  if (key === "stock" && !status.canCheckStock)
    return "Проверьте публикации, цены за последние сутки и ошибки импорта."
  if (key === "visits" && !status.acceptsVisits)
    return "Приём заявок выключен. Для поиска без записи этот шаг можно пропустить."
  return ""
}

function report(status: LaunchStatus, name: string) {
  const { context, review } = status
  const lines = [
    name,
    "Проверка запуска · " + environments[context.environment],
    "Сформировано " + new Date().toISOString(),
    "Версия записи " +
      context.version +
      " · Настройки " +
      context.settingsVersion +
      " · Остатки " +
      context.stockVersion,
    "Каталог " + context.catalogRevision,
    status.updatedAt ? "Последнее изменение " + status.updatedAt : "Проверку пока не сохраняли",
    "",
    "Ответственные",
    ...duties.map(([key, title]) => title + " — " + (review[key] ? "назначен" : "не назначен")),
    "",
    "Отметки администратора",
    ...checks.map(
      ([key, title]) =>
        title +
        " — " +
        (review[key]
          ? "выполнено"
          : status.recheck.includes(key)
            ? "повторить"
            : note(status, key) || "ожидает проверки"),
    ),
    "",
    "Имена и адреса сотрудников доступны в кабинете. Внутренние отметки не заменяют результаты испытаний и решение о запуске.",
  ]
  download(
    new Blob([lines.join("\n") + "\n"], { type: "text/plain;charset=utf-8" }),
    "Проверка-запуска.txt",
  )
}
type Props = {
  status: LaunchStatus
  board: Board
  dirty: RefObject<boolean>
  go: (tab: Tab) => void
  apply: Change
  run: StaffAction
}

export function Launch({ status, board, dirty, go, apply, run }: Props) {
  const [review, edit] = useState(status.review)
  const changed = JSON.stringify(review) !== JSON.stringify(status.review)
  const update = (patch: Partial<Review>) => {
    const next = { ...review, ...patch }
    dirty.current = JSON.stringify(next) !== JSON.stringify(status.review)
    edit(next)
  }
  const { context } = status
  const people = duties.filter(([field]) => review[field]).length
  const done = checks.filter(([key]) => review[key]).length
  const save = () =>
    apply(async () => {
      const result = await api<LaunchStatus>("/admin/launch", "PUT", { expected: context, review })
      edit(result.review)
      dirty.current = false
      return "Проверка сохранена · Версия " + result.context.version
    })
  const summary = () =>
    void run(async () => {
      const latest = await api<LaunchStatus>("/admin/launch")
      if (JSON.stringify(latest) !== JSON.stringify(status))
        throw Error("Сведения изменились. Обновите кабинет перед выгрузкой.")
      report(latest, board.organization?.name ?? "Проверка запуска")
    })
  return (
    <div className="launch">
      <header className="launch-heading">
        <div>
          <span>{environments[context.environment]}</span>
          <h3>Проверка запуска</h3>
          <p>Внутренняя запись для команды. Сохранение не публикует планы и не меняет права.</p>
        </div>
        <button type="button" className="secondary" disabled={changed} onClick={summary}>
          <Download size={16} /> Скачать сводку
        </button>
      </header>
      <div className="launch-columns">
        <section>
          <h4>
            <UsersRound size={18} />
            Ответственные{" "}
            <span>
              {people} из {duties.length}
            </span>
          </h4>
          {duties.map(([key, title, detail]) => (
            <label key={key} className="launch-duty">
              <strong>{title}</strong>
              <small>{detail}</small>
              <select
                aria-label={title}
                value={review[key] ?? ""}
                onChange={(e) => update({ [key]: e.target.value || null })}
              >
                <option value="">Не назначен</option>
                {board.team
                  .filter(
                    (m) =>
                      m.email && (m.role === "admin" || (key === "support" && m.role !== "annotator")),
                  )
                  .map((m) => (
                    <option key={m.actor} value={m.actor}>
                      {m.email} · {roleNames[m.role]}
                    </option>
                  ))}
              </select>
            </label>
          ))}
          <p>
            Эксплуатацию и остановку можно поручить администратору. В поддержку можно также назначить
            редактора или менеджера.
          </p>
          <button className="link" onClick={() => go("Сотрудники")}>
            Управлять сотрудниками
          </button>
        </section>
        <section>
          <h4>
            <ClipboardCheck size={18} />
            Перед запуском{" "}
            <span>
              {done} из {status.acceptsVisits ? checks.length : checks.length - 1}
            </span>
          </h4>
          {checks.map(([key, title, detail]) => (
            <label key={key} className="launch-mark">
              <input
                type="checkbox"
                aria-label={title}
                disabled={!!note(status, key)}
                checked={review[key]}
                onChange={(e) => update({ [key]: e.target.checked })}
              />
              <span>
                <strong>{title}</strong>
                <small>{note(status, key) || detail}</small>
                {status.recheck.includes(key) && !review[key] && <b>Нужна повторная проверка</b>}
              </span>
            </label>
          ))}
          <p>При ошибке откройте нужный тип в разделе «Планировки» и нажмите «Снять с публикации».</p>
          <button className="link" onClick={() => go("Планировки")}>
            Перейти к планировкам
          </button>
        </section>
      </div>
      <div className="save-settings">
        <span>
          {changed
            ? "Есть несохранённые изменения"
            : status.updatedAt
              ? "Обновлено " + date(status.updatedAt) + " · Версия " + context.version
              : "Запись пока не сохранена"}
        </span>
        <button className="primary" onClick={save} disabled={!changed}>
          <Save size={16} />
          Сохранить проверку
        </button>
      </div>
    </div>
  )
}
