import { useState } from "react"
import { Download, FileArchive, FileSpreadsheet, Plus } from "lucide-react"
import template from "../../examples/stock.csv?raw"
import { api, download, waitJob } from "./api"
import { date, price, uuid, type Started } from "./types"
import type { Batch, Board, Change, Issue, Listing, Report } from "./catalogTypes"

const labels: Record<string, string> = {
  sold: "Продана",
  available: "Свободна",
  reserved: "Бронь",
  missing: "Нет в снимке",
  running: "В работе",
  complete: "Готово",
  failed: "Ошибка",
  pending: "В очереди",
  cancelled: "Отменено",
  snapshot: "Сверка",
  csv: "Квартиры",
  zip: "Чертежи",
}
type Props = { data: Board; apply: Change }
function Errors({ rows }: { rows: Issue[] }) {
  if (!rows.length) return null
  return (
    <details>
      <summary>Строки с ошибками · {rows.length}</summary>
      <button
        className="link"
        onClick={() =>
          download(
            new Blob(
              [
                [
                  "Строка,Поле,Причина",
                  ...rows.map((row) => [row.row, row.field, row.reason].join(",")),
                ].join("\n"),
              ],
              { type: "text/csv;charset=utf-8" },
            ),
            "errors.csv",
          )
        }
      >
        <Download size={15} /> Скачать отчёт
      </button>
      {rows.map((issue) => (
        <div key={issue.row} className="staff-row">
          <b>Строка {issue.row}</b>
          <span>{issue.field}</span>
          <span>{issue.reason}</span>
        </div>
      ))}
    </details>
  )
}
export function CatalogueImport({ data, apply }: Props) {
  const [report, setReport] = useState<Report>()
  const [csv, choose] = useState<File>()
  const [zip, drawings] = useState<File>()
  const confirm = (id: string) =>
    apply(async () => {
      const job = await api<Started>("/admin/imports/" + id + "/confirm", "POST")
      setReport(undefined)
      await waitJob(job.id, "catalog")
      return "Импорт завершён. Итоги доступны в истории загрузок."
    })
  const review = (item: Batch) =>
    apply(async () => {
      await api("/admin/inventory/" + item.job + "/start", "POST")
      await waitJob(item.job!, "catalog")
      return "Сверка выполнена"
    })
  return (
    <>
      <div className="staff-columns">
        <div className="staff-box">
          <h3>
            <FileSpreadsheet size={19} /> Квартиры из CSV
          </h3>
          <p>До 2 000 строк в UTF-8. Время с часовым поясом, цена в рублях.</p>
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
            <span>{csv?.name || "Файл не выбран"}</span>
            <input
              type="file"
              aria-label="Файл квартир CSV"
              accept=".csv,text/csv"
              onChange={(e) => {
                choose(e.target.files?.[0])
                setReport(undefined)
              }}
            />
          </label>
          <button
            className="secondary"
            disabled={!csv}
            onClick={() =>
              apply(async () => {
                if (!csv || csv.size > 2000000) throw Error("Выберите файл меньше 2 МБ")
                const text = await csv.text()
                setReport(await api<Report>("/admin/imports", "POST", { csv: text }))
                return "Проверьте строки перед импортом"
              })
            }
          >
            Проверить CSV
          </button>
        </div>
        <div className="staff-box">
          <h3>
            <FileArchive size={19} /> Чертежи из ZIP
          </h3>
          <p>
            Сначала добавьте квартиры. В архиве до 100 PDF, PNG или JPEG без папок. Назовите файл по коду
            типа, например studio-g.pdf.
          </p>
          <label className="staff-file">
            <strong>Выбрать ZIP</strong>
            <span>{zip?.name || "Архив не выбран"}</span>
            <input
              type="file"
              aria-label="Архив чертежей ZIP"
              accept=".zip"
              onChange={(e) => drawings(e.target.files?.[0])}
            />
          </label>
          <button
            className="secondary"
            disabled={!zip}
            onClick={() =>
              apply(async () => {
                if (!zip || zip.size > 32 * 1024 ** 2) throw Error("Выберите архив до 32 МБ")
                const job = await api<Started>("/admin/drawings", "POST", zip)
                await waitJob(job.id, "catalog")
                return "Архив разобран. Откройте тип на вкладке «Планировки»."
              })
            }
          >
            Загрузить ZIP
          </button>
        </div>
      </div>
      {report && (
        <div className="staff-box">
          <h3>Предпросмотр · принято {report.accepted}</h3>
          <Errors rows={report.errors} />
          <div className="staff-table">
            <table>
              <thead>
                <tr>
                  {["Квартира", "Объект", "Тип", "Цена", "Статус", "Событие"].map((heading) => (
                    <th key={heading}>{heading}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {report.rows.map((row, i) => (
                  <tr key={i}>
                    <td>{row.unitId}</td>
                    <td>
                      {row.complex} · {row.building}
                    </td>
                    <td>{row.typeId}</td>
                    <td>{price(row.price)}</td>
                    <td>{labels[row.status]}</td>
                    <td>{date(row.eventAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {report.accepted > 50 && <p>Показаны первые 50 записей.</p>}
          <button
            className="primary"
            disabled={!report.accepted || !!data.batches.find((b) => b.id === report.id)?.job}
            onClick={() => confirm(report.id)}
          >
            Импортировать строки · {report.accepted}
          </button>
        </div>
      )}
      <h3>История загрузок</h3>
      {!data.batches.length && <p>Ещё нет загрузок.</p>}
      {data.batches.map((item) => {
        const result = item.result
        return (
          <div key={item.id}>
            <div className="staff-row">
              <div className="staff-grow">
                <strong>
                  {labels[item.kind]} · {item.id.slice(0, 8)}
                </strong>
                <span>
                  {date(item.receivedAt)} · {item.accepted} записей
                </span>
              </div>
              {!item.job ? <span>Предпросмотр</span> : <strong>{labels[item.state!]}</strong>}
              {item.kind === "snapshot" && item.state === "pending" && (
                <>
                  <span>{date(item.readyAt!)}</span>
                  <button className="secondary" onClick={() => review(item)}>
                    Сверить сейчас
                  </button>
                </>
              )}
              {result && (
                <span>
                  {item.kind === "snapshot"
                    ? "Пропало " + result.missing + " · Не подтверждено " + result.unconfirmed
                    : item.kind === "csv"
                      ? "Применено " + result.applied + " · Пропущено " + result.ignored
                      : "Добавлено " + result.accepted}
                </span>
              )}
              {item.kind === "csv" && item.id !== report?.id && (
                <button
                  className="link"
                  onClick={() =>
                    apply(async () => {
                      setReport(await api<Report>("/admin/imports/" + item.id))
                      return "Отчёт открыт выше"
                    })
                  }
                >
                  Открыть отчёт
                </button>
              )}
            </div>
            {result?.errors && <Errors rows={result.errors} />}
          </div>
        )
      })}
    </>
  )
}

function NewUnitForm({ data, apply, close }: Props & { close: () => void }) {
  const existing = data.units.filter((item) => item.source === "manual")
  const [values, set] = useState({
    complex: "",
    complexId: "",
    building: "",
    buildingId: "",
    typeId: "",
    unitId: "",
    city: "",
  })
  const change = (patch: Partial<typeof values>) => set({ ...values, ...patch })
  const field = (key: keyof typeof values, label: string, code = false) => (
    <label>
      {label}
      <input
        required={!code}
        maxLength={code ? 80 : 128}
        pattern={code ? "[A-Za-z0-9_\\-]{1,80}" : undefined}
        value={values[key]}
        onChange={(event) => change({ [key]: event.target.value })}
        placeholder={code ? "Создать код" : undefined}
      />
    </label>
  )
  return (
    <form
      className="staff-box"
      onSubmit={(event) => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        const code = (prefix: string, value: string) => value || prefix + "-" + uuid().slice(0, 10)
        const row = {
          ...values,
          complexId: code("c", values.complexId),
          buildingId: code("b", values.buildingId),
          typeId: code("p", values.typeId),
          unitId: code("u", values.unitId),
          floor: Number(form.get("floor")),
          rooms: Number(form.get("rooms")),
          price: Number(form.get("price")),
          status: form.get("status"),
        }
        apply(async () => {
          await api("/admin/units", "POST", row)
          close()
          return (
            "Квартира " +
            row.unitId +
            " добавлена. Проверьте тип " +
            row.typeId +
            " в разделе «Планировки»."
          )
        })
      }}
    >
      <h3>Новая квартира</h3>
      {!!existing.length && (
        <label>
          Взять за основу
          <select
            value=""
            onChange={(event) => {
              const found = existing.find((item) => item.id === event.target.value)
              if (found)
                change({
                  city: found.city,
                  building: found.building,
                  buildingId: found.buildingId,
                  complex: found.complex,
                  complexId: found.complexId,
                  typeId: found.typeId,
                })
            }}
          >
            <option value="">Выберите похожую квартиру</option>
            {existing.map((row) => (
              <option key={row.id} value={row.id}>
                {row.complex} · {row.building} · {row.typeId} · {row.id}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="staff-columns">
        {field("city", "Город")}
        {field("complex", "Жилой комплекс")}
        {field("building", "Корпус")}
        <label>
          Цена квартиры, ₽<input name="price" type="number" min={1} max={1e12} step={1} required />
        </label>
        <label>
          Этаж
          <input name="floor" type="number" min={-10} max={300} step={1} required />
        </label>
        <label>
          Комнат · 0 для студии
          <input name="rooms" type="number" min={0} max={20} step={1} required />
        </label>
        <label>
          Наличие
          <select name="status" required>
            {["available", "reserved", "sold"].map((key) => (
              <option key={key} value={key}>
                {labels[key]}
              </option>
            ))}
          </select>
        </label>
        {field("unitId", "Код квартиры", true)}
      </div>
      <p>
        Оставьте коды пустыми, и мы создадим их. Для повторного использования укажите те же коды из
        латинских букв, цифр, дефисов и подчёркиваний.
      </p>
      <div className="tariff-fields">
        {field("complexId", "Код ЖК", true)}
        {field("buildingId", "Код корпуса", true)}
        {field("typeId", "Тип плана", true)}
      </div>
      <div className="pair">
        <button type="button" className="secondary" onClick={close}>
          Отмена
        </button>
        <button className="primary">Создать квартиру</button>
      </div>
    </form>
  )
}

export function Inventory({ data, apply }: Props) {
  const [adding, add] = useState(!data.units.length)
  const [filter, search] = useState("")
  const [source, pick] = useState("")
  const [units, enter] = useState("")
  const sources = [...new Set(data.units.map((unit) => unit.source))]
  const list = data.units.filter((row) =>
    [row.id, row.typeId, row.complex, row.building]
      .join(" ")
      .toLowerCase()
      .includes(filter.trim().toLowerCase()),
  )
  const [current, edit] = useState<Listing>()
  return (
    <>
      {adding ? (
        <NewUnitForm
          data={data}
          apply={apply}
          close={() => {
            add(false)
            search("")
          }}
        />
      ) : (
        <button
          className="secondary"
          onClick={() => {
            edit(undefined)
            add(true)
          }}
        >
          <Plus size={16} />
          Добавить квартиру
        </button>
      )}
      {!!data.units.length && (
        <details>
          <summary>Сверить остатки по источнику</summary>
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault()
              apply(async () => {
                const available = units.split(/[\s,]+/).filter(Boolean)
                if (!available.length) throw Error("Добавьте коды квартир")
                await api("/admin/inventory", "POST", {
                  source,
                  available,
                  asOf: new Date().toISOString(),
                })
                enter("")
                return "Сверка запланирована на 01:00 UTC. Статус на вкладке «Импорт»."
              })
            }}
          >
            <label>
              Источник
              <select required value={source} onChange={(e) => pick(e.target.value)}>
                <option value="">Выберите источник</option>
                {sources.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
            <label>
              Все свободные квартиры на текущий момент
              <textarea
                placeholder="a12, a24"
                value={units}
                onChange={(e) => enter(e.target.value)}
                required
              />
            </label>
            <label className="check">
              <input type="checkbox" required />
              Список полный. Отсутствующие свободные квартиры будут сняты с показа.
            </label>
            <button className="secondary">Запланировать сверку</button>
          </form>
        </details>
      )}
      <input
        aria-label="Найти квартиру"
        type="search"
        placeholder="Код квартиры, тип, корпус или комплекс"
        value={filter}
        onChange={(e) => search(e.target.value)}
      />
      {current && (
        <form
          className="staff-box"
          onSubmit={(e) => {
            e.preventDefault()
            apply(async () => {
              const { id, ...rest } = current
              const response = await api<{ applied: number }>("/admin/changes", "POST", {
                version: 1,
                previousAt: current.eventAt,
                rows: [{ ...rest, unitId: id, eventAt: new Date().toISOString() }],
              })
              if (!response.applied)
                throw Error("Запись изменилась в источнике. Обновите список квартир.")
              edit(undefined)
              return "Статус и цена обновлены"
            })
          }}
        >
          <h3>
            {current.id} · {current.complex} · {current.building}
          </h3>
          <div className="pair">
            <label>
              Цена в рублях
              <input
                type="number"
                min={1}
                required
                value={current.price}
                onChange={(e) => edit({ ...current, price: Number(e.target.value) })}
              />
            </label>
            <label>
              Статус
              <select
                value={current.status}
                required
                onChange={(e) => edit({ ...current, status: e.target.value as Listing["status"] })}
              >
                {current.status === "missing" && <option value="">Укажите статус</option>}
                {["available", "reserved", "sold"].map((key) => (
                  <option key={key} value={key}>
                    {labels[key]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="pair">
            <button type="button" className="secondary" onClick={() => edit(undefined)}>
              Отменить
            </button>
            <button className="primary" disabled={current.status === "missing"}>
              Сохранить статус
            </button>
          </div>
        </form>
      )}
      <p className="small">
        {data.units.length === 2000 ? "Показаны последние 2 000 записей. " : ""}Найдено {list.length}
      </p>
      {list.slice(0, 100).map((row) => (
        <div key={row.id} className="staff-row">
          <div className="staff-grow">
            <strong>
              {row.id} · {row.complex}
            </strong>
            <span>
              {row.building} · {row.floor} эт. · {row.typeId}
            </span>
          </div>
          <div className="staff-hint">
            <b>{labels[row.status]}</b>
            <span>{date(row.eventAt)}</span>
          </div>
          <strong>{price(row.price)}</strong>
          <button
            className="link"
            aria-label={"Изменить " + row.id}
            onClick={() => {
              add(false)
              edit(row)
            }}
          >
            Изменить
          </button>
        </div>
      ))}
      {list.length > 100 && <p>Уточните запрос для просмотра остальных квартир.</p>}
    </>
  )
}
