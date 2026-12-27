import "./visits.css"
import { CompanyLinks } from "./Brand"
import { useEffect, useRef, useState } from "react"
import { CalendarCheck, Check, Mail } from "lucide-react"
import { api, message } from "./api"
import { announce } from "./frame"
import { Busy, Modal, Notice } from "./ui"
import { type Session, type Unit, type Started, date, price, uuid } from "./types"
import { PlanEditor } from "./PlanEditor"
import type { Snapshot } from "./types"
import type { PanelProps } from "./Staff"

export const stageName = {
  requested: "Запрос отправлен",
  confirm_stock: "Проверка наличия",
  confirmed: "Встреча подтверждена",
  visited: "Просмотр состоялся",
  missed: "Не состоялся",
  cancelled: "Отменено",
}
const deliveryName = {
  complete: "Доставлено",
  pending: "В очереди",
  running: "Доставка",
  failed: "Ошибка доставки",
  cancelled: "Снято",
}
type Stage = keyof typeof stageName
type Lead = {
  id: string
  unitId: string
  planId: string
  layoutId: string | null
  stage: Stage
  appointmentAt: string
  revision: number
  delivery: keyof typeof deliveryName
}
type Sale = Lead & {
  email: string
  crmId: string | null
  minutes: number
  complaint: boolean
  canView: boolean
  deliveredAt: string | null
  attempts: number
}
type Props = { user: Session; project: string; unit: Unit; layoutId?: string; close: () => void }
type Availability = { enabled: boolean; emailReady: boolean }
function slot() {
  const local = new Date(Math.ceil((Date.now() + 86400000) / 1800000) * 1800000)
  return new Date(local.valueOf() - local.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
export function Visit({ user, project, unit, layoutId, close }: Props) {
  const [email, fill] = useState(user.email || "")
  const [challenge, sent] = useState("")
  const [confirmation, confirm] = useState("")
  const [code, enter] = useState("")
  const [when, book] = useState(slot)
  const [consent, agree] = useState(false)
  const [busy, wait] = useState(false)
  const [error, warn] = useState("")
  const [contact, availability] = useState<Availability>()
  const [result, save] = useState<Lead>()
  const submission = useRef({ data: "", key: "" })
  const verified = !!(user.email || confirmation)
  const handle = async (work: () => Promise<void>) => {
    wait(true)
    warn("")
    try {
      await work()
    } catch (e) {
      warn(message(e))
    } finally {
      wait(false)
    }
  }
  const check = () =>
    void handle(async () => {
      await api("/choices", "POST", { unitId: unit.id, layoutId }, project)
      announce("selected", unit.id)
      availability(await api<Availability>("/leads/status", "GET", undefined, project))
    })
  useEffect(check, [])
  const send = () =>
    void handle(async () => {
      const step = await api<Started>("/contacts", "POST", { email }, project)
      sent(step.id)
    })
  const verify = () =>
    void handle(async () => {
      const contact = await api<Started & { email: string }>(
        "/contacts/verify",
        "POST",
        { challenge, code },
        project,
      )
      fill(contact.email)
      confirm(contact.id)
      enter("")
    })
  const submit = () =>
    void handle(async () => {
      const body = {
        unitId: unit.id,
        layoutId,
        email,
        confirmation: confirmation || null,
        appointmentAt: new Date(when).toISOString(),
        consentVersion: 1,
        consent,
      }
      const fingerprint = JSON.stringify(body)
      if (submission.current.data !== fingerprint)
        submission.current = { data: fingerprint, key: uuid() }
      save(await api<Lead>("/leads", "POST", body, project, submission.current.key))
      announce("submitted")
    })
  return (
    <Modal title={result ? "Заявка на просмотр" : "Просмотр квартиры"} onClose={close}>
      <div className="form booking">
        <div className="visit-summary">
          <strong>
            Квартира {unit.id} · {price(unit.price)}
          </strong>
          <p>
            {unit.building} · {unit.floor} этаж
          </p>
          <span>
            План {unit.planRevision}
            {layoutId ? " · Расстановка " + layoutId.slice(0, 12) : ""}
          </span>
        </div>
        <CompanyLinks brand={user.site?.brand} />
        {error && <p role="alert">{error}</p>}
        {busy && <Busy text="Проверяем данные" />}
        {result ? (
          <>
            <h3>{stageName[result.stage]}</h3>
            <p>
              {date(result.appointmentAt)} · № {result.id.slice(0, 10)}. Дождитесь подтверждения
              менеджера на почту {email}.
            </p>
            <button className="primary" onClick={close}>
              <Check size={18} /> Понятно
            </button>
          </>
        ) : !contact ? (
          error && (
            <button className="secondary" onClick={check}>
              Проверить предложение
            </button>
          )
        ) : !contact.enabled || (!contact.emailReady && !user.email) ? (
          <p>
            Квартира выбрана. Запись через сайт пока не подключена. Уточните время просмотра в отделе
            продаж застройщика.
          </p>
        ) : (
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault()
              if (verified) submit()
              else if (challenge) verify()
              else send()
            }}
          >
            {unit.stale && (
              <p className="note">Остатки не обновлялись больше суток. Менеджер подтвердит наличие.</p>
            )}
            <label>
              Электронная почта
              <input
                type="email"
                autoComplete="email"
                required
                readOnly={verified || !!challenge}
                value={email}
                onChange={(e) => fill(e.target.value)}
              />
            </label>
            {!verified ? (
              challenge ? (
                <>
                  <label>
                    Код из письма
                    <input
                      inputMode="numeric"
                      pattern="[0-9]{6}"
                      autoComplete="one-time-code"
                      maxLength={6}
                      required
                      value={code}
                      onChange={(e) => enter(e.target.value)}
                    />
                  </label>
                  <button
                    className="link"
                    type="button"
                    onClick={() => {
                      sent("")
                      enter("")
                      warn("")
                    }}
                  >
                    Изменить почту или запросить другой код
                  </button>
                  <button className="primary" disabled={busy}>
                    Подтвердить адрес
                  </button>
                </>
              ) : (
                <button className="primary" disabled={busy}>
                  <Mail size={17} />
                  Получить код для записи
                </button>
              )
            ) : (
              <>
                <label>
                  Желаемое время просмотра
                  <input
                    type="datetime-local"
                    value={when}
                    required
                    step={1800}
                    onChange={(e) => {
                      book(e.target.value)
                      agree(false)
                    }}
                  />
                </label>
                <p className="small">
                  Часовой пояс · {Intl.DateTimeFormat().resolvedOptions().timeZone}. Шаг 30 минут. Запись
                  на 60 дней вперёд.
                </p>
                <p>
                  Менеджеру «{user.name}» и в CRM передадим подтверждённую почту, номер квартиры, план,
                  время, номер заявки и отметку о согласии.{" "}
                  {layoutId
                    ? "Также передадим временную ссылку на эту расстановку с размерами мебели, действующую до 72 часов. "
                    : ""}
                  Ваши загруженные файлы останутся в проекте.
                </p>
                <Notice />
                <label className="check">
                  <input
                    type="checkbox"
                    checked={consent}
                    required
                    onChange={(e) => agree(e.target.checked)}
                  />
                  Согласен на передачу указанных данных для организации просмотра
                </label>
                <button className="primary" disabled={!consent || busy}>
                  <CalendarCheck size={18} />
                  Отправить заявку
                </button>
              </>
            )}
          </form>
        )}
      </div>
    </Modal>
  )
}

export function Visits({ project, close }: { project: string; close: () => void }) {
  const [rows, load] = useState<Lead[]>()
  const [error, warn] = useState("")
  const [busy, wait] = useState(false)
  const refresh = async (row?: Lead) => {
    wait(true)
    warn("")
    try {
      if (row)
        await api("/leads/" + row.id + "/cancel?expected=" + row.revision, "POST", undefined, project)
      load(await api<Lead[]>("/leads", "GET", undefined, project))
    } catch (e) {
      warn(message(e))
    } finally {
      wait(false)
    }
  }
  useEffect(() => {
    void refresh()
  }, [project])
  return (
    <Modal title="Мои просмотры" onClose={close}>
      <div className="form">
        {error && <p role="alert">{error}</p>}
        {busy && <Busy />}
        {rows?.length === 0 && (
          <p>Для записи откройте квартиры подходящей планировки и выберите время.</p>
        )}
        {rows?.map((row) => (
          <div className="staff-box" key={row.id}>
            <strong>
              Квартира {row.unitId} · {date(row.appointmentAt)}
            </strong>
            <p>
              {stageName[row.stage]} · {deliveryName[row.delivery]}
            </p>
            {["requested", "confirm_stock", "confirmed"].includes(row.stage) && (
              <details>
                <summary>Отменить просмотр</summary>
                <button className="link danger" disabled={busy} onClick={() => void refresh(row)}>
                  Подтверждаю отмену
                </button>
              </details>
            )}
          </div>
        ))}
        <button className="secondary" disabled={busy} onClick={() => void refresh()}>
          Обновить
        </button>
      </div>
    </Modal>
  )
}

export function Ordinary({ user, project }: { user: Session; project: string }) {
  const [units, list] = useState<Unit[]>()
  const [selected, choose] = useState<Unit>()
  const [filter, search] = useState("")
  const [rooms, change] = useState("")
  const [priceLimit, budget] = useState("")
  const [error, warn] = useState("")
  const [mine, show] = useState(false)
  const load = () => {
    warn("")
    void api<Unit[]>("/widget/units")
      .then(list)
      .catch((e) => warn(message(e)))
  }
  useEffect(load, [])
  const rows = units?.filter(
    (row) =>
      (!rooms || row.rooms === Number(rooms)) &&
      (!priceLimit || row.price <= Number(priceLimit)) &&
      [row.building, row.city, row.id].join(" ").toLowerCase().includes(filter.toLowerCase()),
  )
  return (
    <main className="ordinary">
      <header>
        <h1>{user.name}</h1>
        <button className="secondary" onClick={() => show(true)}>
          Мои просмотры
        </button>
      </header>
      <h2>Квартиры в продаже</h2>
      <div className="ordinary-filters">
        <label>
          Город, дом или номер
          <input type="search" value={filter} onChange={(e) => search(e.target.value)} />
        </label>
        <label>
          Комнаты
          <select value={rooms} onChange={(e) => change(e.target.value)}>
            <option value="">Любые</option>
            {[...new Set(units?.map((u) => u.rooms))]
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n || "Студия"}
                </option>
              ))}
          </select>
        </label>
        <label>
          Цена до, ₽
          <input type="number" min={1} value={priceLimit} onChange={(e) => budget(e.target.value)} />
        </label>
      </div>
      {error ? (
        <>
          <p role="alert">{error}</p>
          <button className="link" onClick={load}>
            Обновить
          </button>
        </>
      ) : !rows ? (
        <Busy text="Загружаем квартиры" />
      ) : (
        rows.length === 0 && <p>Попробуйте другие условия</p>
      )}
      <section className="ordinary-grid">
        {rows?.map((row) => (
          <article key={row.id} className="staff-box">
            <h3>
              {row.rooms ? row.rooms + " комн." : "Студия"} · № {row.id}
            </h3>
            <p>
              {row.building} · {row.floor} эт.
            </p>
            <strong>{price(row.price)}</strong>
            {row.stale && <span>Наличие уточнит менеджер</span>}
            <button className="primary" onClick={() => choose(row)}>
              Выбрать квартиру
            </button>
          </article>
        ))}
      </section>
      {selected && (
        <Visit
          user={user}
          project={project}
          unit={selected}
          close={() => {
            choose(undefined)
            load()
          }}
        />
      )}
      {mine && <Visits project={project} close={() => show(false)} />}
    </main>
  )
}

export function Sales({ run, busy, close, feedback }: PanelProps) {
  return (
    <Modal title="Просмотры и продажи" wide onClose={close}>
      <div className="staff">
        {feedback}
        <SalesList busy={busy} run={run} />
      </div>
    </Modal>
  )
}
export function SalesList({ run, busy }: Pick<PanelProps, "run" | "busy">) {
  const [rows, setRows] = useState<Sale[]>([])
  const [current, edit] = useState<Sale>()
  const [layout, open] = useState<Snapshot>()
  const [filter, search] = useState("")
  const refresh = async () => setRows(await api<Sale[]>("/sales"))
  useEffect(() => {
    void run(refresh)
  }, [])
  const failures = rows.filter((row) => row.delivery === "failed")
  return (
    <>
      {!!failures.length && (
        <p role="alert">
          Требуют повторной доставки · {failures.length}. Проверьте подключение CRM и повторите отправку.
        </p>
      )}
      <div className="staff-pair">
        <input
          type="search"
          placeholder="Квартира, почта, заявка или встреча"
          aria-label="Найти заявку"
          value={filter}
          onChange={(e) => search(e.target.value)}
        />
        <button className="secondary" disabled={busy} onClick={() => void run(refresh)}>
          Обновить заявки
        </button>
      </div>
      {!busy && !rows.length && <p>Заявок пока нет.</p>}
      {rows
        .filter((row) =>
          [row.id, row.email, row.unitId, row.crmId]
            .join(" ")
            .toLowerCase()
            .includes(filter.trim().toLowerCase()),
        )
        .map((row) => (
          <div key={row.id} className="staff-row">
            <div className="staff-grow">
              <strong>
                {row.unitId} · {date(row.appointmentAt)}
              </strong>
              <span>{row.email}</span>
              <span>
                {stageName[row.stage]} · Заявка {row.id.slice(0, 10)}
              </span>
            </div>
            <div className="staff-hint">
              <b>{deliveryName[row.delivery]}</b>
              <span>{row.deliveredAt ? date(row.deliveredAt) : "Попыток " + row.attempts}</span>
            </div>
            {row.delivery === "failed" && (
              <button
                className="secondary"
                onClick={() =>
                  void run(async () => {
                    await api("/sales/" + row.id + "/retry", "POST")
                    await refresh()
                    return "Повторная отправка запланирована"
                  })
                }
              >
                Повторить
              </button>
            )}
            {row.canView && (
              <button
                className="link"
                onClick={() =>
                  void run(async () => open(await api<Snapshot>("/sales/" + row.id + "/layout")))
                }
              >
                Схема
              </button>
            )}
            <button className="secondary" onClick={() => edit(row)}>
              Встреча
            </button>
          </div>
        ))}
      {layout && (
        <Modal title={"Переданная схема · " + layout.plan.title} wide onClose={() => open(undefined)}>
          <div className="sale-plan">
            <PlanEditor
              plan={layout.plan}
              positions={layout.positions}
              items={layout.furniture.items}
              result={layout}
            />
          </div>
          <p>
            Версия {layout.plan.id}
            {layout.stale ? " · Архивная версия" : ""}
          </p>
          <Notice />
        </Modal>
      )}
      {current && (
        <Meeting
          sale={current}
          close={() => edit(undefined)}
          save={(body) => {
            edit(undefined)
            void run(async () => {
              await api("/sales/" + current.id, "PUT", body)
              await refresh()
              return "Итог встречи сохранён"
            })
          }}
        />
      )}
    </>
  )
}

function Meeting({
  sale,
  close,
  save,
}: {
  sale: Sale
  close: () => void
  save: (value: object) => void
}) {
  const [stage, setStage] = useState<Stage>(sale.stage)
  const [confirmed, check] = useState(false)
  const [complaint, flag] = useState(sale.complaint)
  const [minutes, track] = useState(sale.minutes)
  const allowed: Stage[] = [sale.stage]
  if (sale.stage === "requested" || sale.stage === "confirm_stock")
    allowed.push("confirmed", "cancelled")
  if (sale.stage === "confirmed") allowed.push("visited", "missed", "cancelled")
  return (
    <Modal title={"Встреча · " + sale.unitId} onClose={close}>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault()
          save({ expected: sale.revision, stage, stockConfirmed: confirmed, minutes, complaint })
        }}
      >
        <p>
          {date(sale.appointmentAt)} · {sale.email}
        </p>
        <p className="small">
          Заявка {sale.id}
          <br />
          CRM · {sale.crmId || deliveryName[sale.delivery]}
        </p>
        <label>
          Итог встречи
          <select value={stage} onChange={(e) => setStage(e.target.value as Stage)}>
            {allowed.map((name) => (
              <option key={name} value={name}>
                {stageName[name]}
              </option>
            ))}
          </select>
        </label>
        {stage === "confirmed" && sale.stage !== "confirmed" && (
          <label className="check">
            <input
              type="checkbox"
              required
              checked={confirmed}
              onChange={(e) => check(e.target.checked)}
            />
            Проверил наличие и подтвердил время с покупателем
          </label>
        )}
        <label>
          Суммарное время менеджера, мин
          <input
            type="number"
            min={0}
            max={1440}
            required
            value={minutes}
            onChange={(e) => track(Number(e.target.value))}
          />
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={complaint}
            disabled={sale.complaint}
            onChange={(e) => flag(e.target.checked)}
          />
          Зарегистрирована жалоба
        </label>
        <button className="primary">Сохранить итог</button>
      </form>
    </Modal>
  )
}
