import { useRef, useState, type ReactNode } from "react"
import { CheckCircle2, Columns3, Download, FileSpreadsheet, Upload } from "lucide-react"
import template from "../../examples/stock.csv?raw"
import { api, download } from "./api"
import { price } from "./types"
import type { Change, Report } from "./catalogTypes"
import {
  asText,
  checkMapping,
  columns,
  common,
  constant,
  convert,
  heading,
  readSheet,
  restoreScheme,
  saveScheme,
  states,
  suggest,
  unassigned,
  unmapped,
  type Mapping,
  type Sheet,
} from "./stockFile"
import "./stockFile.css"

type Selection = { sheet: Sheet; map: Mapping; overrides: Map<string, string>; expanded: boolean }

function Align({
  selection,
  change,
  load,
  error,
  preview,
}: {
  selection: Selection
  change: (next: Selection) => void
  load: (file: File) => void
  error: string
  preview: () => void
}) {
  const { sheet, map, overrides } = selection
  const issues = checkMapping(sheet, map)
  const custom = unmapped(sheet, map)
  const available = columns.length - issues.size
  const details =
    "Строк · " +
    sheet.rows.length +
    "   /   Столбцов · " +
    sheet.header.length +
    "   /   " +
    sheet.encoding
  const update = (field: keyof Mapping, column: number, fixed = "") => {
    change({
      ...selection,
      map: { ...map, [field]: { column, fixed } },
      overrides: field === "status" ? new Map() : overrides,
    })
  }
  const downloadSchema = () =>
    download(new Blob([saveScheme(sheet, map)], { type: "application/json" }), "spacefit-columns.json")
  return (
    <section className="staff-box csv-map" aria-label="Сопоставление столбцов">
      <div className="csv-tools">
        <div>
          <h3>
            <Columns3 size={19} />
            Сопоставление столбцов
          </h3>
          <p>{details}</p>
        </div>
        <div className="csv-actions">
          <label className="csv-load">
            <Upload size={15} />
            Загрузить схему
            <input
              type="file"
              accept=".json,application/json"
              aria-label="Загрузить схему"
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ""
                if (file) load(file)
              }}
            />
          </label>
          <button className="secondary" disabled={!!issues.size} onClick={downloadSchema}>
            <Download size={15} />
            Скачать схему
          </button>
        </div>
      </div>
      {error && (
        <div className="csv-warning" role="alert">
          {error}
        </div>
      )}
      <p>
        Сверьте поля по первой строке. На проверку уйдут только выбранные данные. Схема запомнит названия
        столбцов без значений.
      </p>
      <details className="csv-format">
        <summary>Как указать коды, цену и время</summary>
        <p>
          Для кодов используйте латинские буквы, цифры, дефис и подчёркивание. Сохраняйте одинаковые коды
          при каждой выгрузке. Для студии укажите 0, цену задайте в целых рублях.
        </p>
        <p>
          Пример времени обновления — 15.01.2026 10:00 +03:00. Укажите фактическое время сверки с
          источником. Оно влияет на доступность записи на просмотр.
        </p>
      </details>
      <div className="csv-grid">
        {columns.map(([id, title]) => {
          const { column, fixed } = map[id]
          const raw = column >= 0 ? sheet.rows[0][column] : ""
          const parsed = asText(raw, id, overrides)
          const example =
            id === "status"
              ? (states.find(([code]) => code === parsed)?.[1] ?? "")
              : id === "price" && parsed && Number(parsed) <= 1e12
                ? price(Number(parsed))
                : id === "rooms" && parsed === "0"
                  ? "Студия"
                  : id === "event_at" && parsed
                    ? raw
                    : parsed
          return (
            <div key={id} className={"csv-cell" + (issues.has(id) ? " missing" : "")}>
              <label>
                <span>{title}</span>
                <select
                  aria-label={"Столбец · " + title}
                  value={column === constant ? "constant" : String(column)}
                  onChange={(event) =>
                    update(id, event.target.value === "constant" ? constant : Number(event.target.value))
                  }
                >
                  <option value={unassigned}>Выберите столбец</option>
                  {common.has(id) && <option value="constant">Одно значение для всех</option>}
                  {sheet.header.map((name, i) => (
                    <option key={i} value={i}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
              {column === constant ? (
                <input
                  type="text"
                  maxLength={120}
                  value={fixed}
                  aria-label={"Значение · " + title}
                  placeholder={id === "event_at" ? "ДД.ММ.ГГГГ 12:00 +03:00" : "Укажите значение"}
                  onChange={(event) => update(id, constant, event.target.value)}
                />
              ) : (
                <small title={example}>
                  {issues.get(id) ?? (example || "Уточните значение в первой строке")}
                </small>
              )}
            </div>
          )
        })}
      </div>
      {custom.length > 0 && (
        <div className="csv-status">
          <h4>Статусы из вашей выгрузки</h4>
          <p>
            Укажите значение каждого статуса. Нераспознанные строки попадут в отчёт об ошибках и не
            изменят наличие.
          </p>
          {custom.length > 10 ? (
            <p className="csv-warning">
              Более десяти незнакомых статусов. Проверьте столбец и приведите значения к одному формату.
            </p>
          ) : (
            <div className="csv-grid">
              {custom.map((raw) => (
                <label key={raw}>
                  <span>{raw}</span>
                  <select
                    aria-label={"Статус · " + raw}
                    value={overrides.get(raw) ?? ""}
                    onChange={(event) =>
                      change({
                        ...selection,
                        overrides: new Map(overrides).set(raw, event.target.value),
                      })
                    }
                  >
                    <option value="">Не загружать</option>
                    {states.map(([id, name]) => (
                      <option key={id} value={id}>
                        {name}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
          )}
        </div>
      )}
      <div className="csv-tools">
        <strong role="status">
          {!issues.size && <CheckCircle2 size={17} />}Заполнено {available} из {columns.length}
        </strong>
        <button className="primary" disabled={!!issues.size} onClick={preview}>
          Проверить CSV
        </button>
      </div>
    </section>
  )
}

export function StockUpload({
  apply,
  report,
  children,
}: {
  apply: Change
  report: (report: Report | undefined) => void
  children: ReactNode
}) {
  const [fileName, name] = useState("")
  const [selection, select] = useState<Selection>()
  const [error, warn] = useState("")
  const revision = useRef(0)
  const change = (next: Selection | undefined) => {
    revision.current++
    select(next)
    report(undefined)
    warn("")
  }
  const read = async (file: File) => {
    name(file.name)
    change(undefined)
    const ticket = revision.current
    try {
      if (file.size > 2000000) throw Error("Выберите файл до 2 МБ")
      const sheet = readSheet(await file.arrayBuffer())
      if (ticket !== revision.current) return
      const map = suggest(sheet)
      const expanded = sheet.header.join(",") !== heading || unmapped(sheet, map).length > 0
      change({ sheet, map, expanded, overrides: new Map() })
    } catch (problem) {
      if (ticket === revision.current)
        warn(problem instanceof Error ? problem.message : "Не удалось открыть таблицу")
    }
  }
  const load = async (file: File) => {
    if (!selection) return
    const ticket = ++revision.current
    report(undefined)
    try {
      if (file.size > 16384) throw Error("Выберите схему до 16 КБ")
      const map = restoreScheme(selection.sheet, await file.text())
      if (ticket === revision.current) change({ ...selection, map, overrides: new Map() })
    } catch (problem) {
      if (ticket === revision.current)
        warn(problem instanceof Error ? problem.message : "Не удалось прочитать схему")
    }
  }
  const preview = () => {
    if (!selection) return
    const ticket = revision.current
    apply(async () => {
      const csv = convert(selection.sheet, selection.map, selection.overrides)
      const next = await api<Report>("/admin/imports", "POST", { csv })
      if (ticket !== revision.current) throw Error("Файл изменился. Проверьте его заново.")
      report(next)
      return "Проверьте строки перед импортом"
    })
  }
  return (
    <>
      <div className="staff-columns">
        <div className="staff-box">
          <h3>
            <FileSpreadsheet size={19} />
            Квартиры из CSV
          </h3>
          <p>
            До 2 000 строк и 2 МБ. Выберите свою выгрузку или скачайте образец. Укажите цену в рублях и
            время с часовым поясом.
          </p>
          <button
            className="link"
            onClick={() =>
              download(new Blob([template], { type: "text/csv;charset=utf-8" }), "stock.csv")
            }
          >
            <Download size={16} />
            Пример CSV
          </button>
          <label className="staff-file">
            <strong>Выбрать CSV</strong>
            <span>{fileName || "Файл не выбран"}</span>
            <input
              type="file"
              aria-label="Файл квартир CSV"
              accept=".csv,.tsv,text/csv,text/tab-separated-values"
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ""
                if (file) void read(file)
              }}
            />
          </label>
          {!selection && error && (
            <div className="csv-warning" role="alert">
              {error}
            </div>
          )}
          {selection?.expanded ? (
            <p>Настройте соответствие столбцов ниже.</p>
          ) : (
            <div className="csv-actions">
              <button className="secondary" disabled={!selection} onClick={preview}>
                Проверить CSV
              </button>
              {selection && (
                <button className="link" onClick={() => change({ ...selection, expanded: true })}>
                  Настроить столбцы
                </button>
              )}
            </div>
          )}
        </div>
        {children}
      </div>
      {selection?.expanded && (
        <Align selection={selection} change={change} load={load} error={error} preview={preview} />
      )}
    </>
  )
}
