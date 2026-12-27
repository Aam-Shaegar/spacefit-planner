import "./visits.css"
import { CompanyLinks } from "./Brand"
import { useEffect, useRef, useState } from "react"
import { CalendarCheck, Check, Mail } from "lucide-react"
import { Calendar, AddMeeting, localDate, type Slots } from "./Calendar"
import { api, message, RequestError } from "./api"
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
const noticeStatus = {
  pending: "В очереди",
  sending: "Отправляется",
  failed: "Сбой отправки",
  sent: "Принято почтой",
  skipped: "Пропущено",
}
type Stage = keyof typeof stageName
type Lead = {
  updates: boolean
  internal: boolean
  timeZone: string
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
  assignee: string | null
  assigneeEmail: string | null
  assignment: number
  deskNotice: keyof typeof noticeStatus | null
  buyerNotice: keyof typeof noticeStatus | null
  building: string
  floor: number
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
export function Visit({ user, project, unit, layoutId, close }: Props) {
  const [email, fill] = useState(user.email || "")
  const [challenge, sent] = useState("")
  const [confirmation, confirm] = useState("")
  const [code, enter] = useState("")
  const [when, book] = useState("")
  const [slots, show] = useState<Slots>()
  const [consent, agree] = useState(false)
  const [updates, subscribe] = useState(false)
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
  const refreshTimes = async () => {
    agree(false)
    subscribe(false)
    const free = await api<Slots>("/leads/slots", "POST", { unitId: unit.id, layoutId }, project)
    show(free)
    book(free.times[0] || "")
  }
  const check = () =>
    void handle(async () => {
      await api("/choices", "POST", { unitId: unit.id, layoutId }, project)
      announce("selected", unit.id)
      const status = await api<Availability>("/leads/status", "GET", undefined, project)
      if (status.enabled && (status.emailReady || user.email)) await refreshTimes()
      availability(status)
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
        settingsVersion: slots?.version,
        consentVersion: 1,
        consent,
        updates: !!slots?.buyerUpdates && updates,
      }
      const fingerprint = JSON.stringify(body)
      if (submission.current.data !== fingerprint)
        submission.current = { data: fingerprint, key: uuid() }
      try {
        save(await api<Lead>("/leads", "POST", body, project, submission.current.key))
      } catch (e) {
        if (e instanceof RequestError && (e.status === 409 || e.status === 422)) {
          await refreshTimes()
          throw Error(
            "Расписание изменилось. Выберите свободное время и подтвердите передачу данных ещё раз.",
          )
        }
        throw e
      }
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
              {localDate(result)} · № {result.id.slice(0, 10)}. Менеджер получил адрес {email} для связи.
              Проверяйте статус в разделе «Мои просмотры».{" "}
              {result.updates && "Вы включили письма о подтверждении и отмене."}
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
          <p>Квартира выбрана. Онлайн-запись пока отключена. Уточните время у менеджера компании.</p>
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
            {slots && (
              <Calendar
                slots={slots}
                busy={busy}
                value={when}
                change={(moment) => {
                  book(moment)
                  agree(false)
                }}
                refresh={() => void handle(refreshTimes)}
              />
            )}
            {!!when && (
              <>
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
                    <p>
                      Менеджеру «{user.site?.brand.title || user.name}»
                      {slots?.internal ? "" : " и в CRM"} передадим подтверждённую почту, номер квартиры,
                      план, время, номер заявки и отметку о согласии.{" "}
                      {layoutId
                        ? "Менеджер получит временный доступ к этой расстановке с размерами мебели на срок до 72 часов. "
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
                    {slots?.buyerUpdates && (
                      <label className="check">
                        <input
                          type="checkbox"
                          checked={updates}
                          onChange={(event) => subscribe(event.target.checked)}
                        />
                        Письма о подтверждении и отмене просмотра
                      </label>
                    )}
                    <button className="primary" disabled={!when || !consent || busy}>
                      <CalendarCheck size={18} />
                      Отправить заявку
                    </button>
                  </>
                )}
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
  const refresh = async (row?: Lead, stop = false) => {
    wait(true)
    warn("")
    try {
      if (row && stop) await api("/leads/" + row.id + "/notifications", "DELETE", undefined, project)
      else if (row)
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
              Квартира {row.unitId} · {localDate(row)}
            </strong>
            <p>
              {stageName[row.stage]} ·{" "}
              {row.internal ? "В кабинете компании" : deliveryName[row.delivery]}
            </p>
            {row.stage === "confirmed" && <AddMeeting row={row} />}
            {row.updates && ["requested", "confirm_stock", "confirmed"].includes(row.stage) && (
              <button
                type="button"
                className="link"
                disabled={busy}
                onClick={() => void refresh(row, true)}
              >
                Отключить письма об этой встрече
              </button>
            )}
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
const tabs = {
  all: "Все",
  waiting: "Ожидают ответа",
  confirmed: "Подтверждены",
  completed: "Завершены",
  failed: "Сбой доставки",
}
type Group = keyof typeof tabs
type Agent = { actor: string; email: string }
type SalesPage = Record<Exclude<Group, "all">, number> & {
  rows: Sale[]
  offset: number
  total: number
  viewer: string
  team: Agent[]
}
const emptyFilters = { query: "", assigned: "all", day: "", stage: "all" as Group }
const openSale = (sale: Sale) =>
  sale.internal && ["requested", "confirm_stock", "confirmed"].includes(sale.stage)
function ChooseManager({
  sale,
  team,
  setAgent,
  close,
}: {
  sale: Sale
  team: Agent[]
  setAgent: (next: string | null) => void
  close: () => void
}) {
  const [value, setValue] = useState(sale.assignee || "")
  return (
    <Modal title={"Ответственный · " + sale.unitId} onClose={close}>
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault()
          setAgent(value || null)
        }}
      >
        <p>
          {sale.building} · {localDate(sale)}
        </p>
        <label>
          Сотрудник
          <select value={value} onChange={(event) => setValue(event.target.value)}>
            <option value="">Без ответственного</option>
            {team.map((item) => (
              <option value={item.actor} key={item.actor}>
                {item.email}
              </option>
            ))}
          </select>
        </label>
        <p className="small">
          У одного сотрудника может быть только один показ в это время. Покупатель не увидит назначение.
        </p>
        <button className="primary" disabled={value === (sale.assignee || "")}>
          Сохранить назначение
        </button>
      </form>
    </Modal>
  )
}
const limit = 25

export function SalesList({ run, busy }: Pick<PanelProps, "run" | "busy">) {
  const [page, show] = useState<SalesPage>()
  const [current, edit] = useState<Sale>()
  const [layout, open] = useState<Snapshot>()
  const [filter, search] = useState("")
  const [terms, keep] = useState(emptyFilters)
  const [picked, chooseAgent] = useState<Sale>()
  const [day, pickDay] = useState("")
  const refresh = async (next = terms, offset = page?.offset || 0) => {
    const data = await api<SalesPage>("/sales/query", "POST", {
      ...next,
      day: next.day || null,
      offset,
      limit,
    })
    keep(next)
    show(data)
  }
  useEffect(() => {
    void run(() => refresh())
  }, [])
  const query = (stage: Group, assigned = terms.assigned) =>
    void run(() => refresh({ stage, query: filter.trim(), day, assigned }, 0))
  const assign = (sale: Sale, actor: string | null) => {
    chooseAgent(undefined)
    void run(async () => {
      try {
        await api("/sales/" + sale.id + "/assignment", "PUT", {
          actor,
          revision: sale.revision,
          expected: sale.assignment,
        })
      } finally {
        await refresh()
      }
      return actor ? "Ответственный назначен" : "Заявка возвращена в очередь"
    })
  }
  const total = page ? page.waiting + page.confirmed + page.completed : 0
  return (
    <>
      <div className="sales-head">
        <h3>Заявки на просмотр</h3>
        <button className="secondary" disabled={busy} onClick={() => void run(() => refresh())}>
          Обновить заявки
        </button>
      </div>
      <form
        className="sales-search"
        onSubmit={(event) => {
          event.preventDefault()
          query(terms.stage)
        }}
      >
        <input
          type="search"
          maxLength={128}
          placeholder="ЖК, квартира, почта, № заявки"
          aria-label="Найти заявку"
          value={filter}
          onChange={(event) => search(event.target.value)}
        />
        <div className="sales-conditions">
          <label>
            Дата показа
            <input
              max="9999-12-31"
              min="0001-01-01"
              type="date"
              value={day}
              onChange={(event) => pickDay(event.target.value)}
            />
          </label>
          <label>
            Ответственный
            <select
              disabled={busy}
              value={terms.assigned}
              onChange={(event) => query(terms.stage, event.target.value)}
            >
              <option value="all">Все заявки</option>
              <option value="mine">Мои заявки</option>
              <option value="free">Без ответственного</option>
            </select>
          </label>
        </div>
        {(terms.query || filter || terms.day || day || terms.assigned !== "all") && (
          <button
            type="button"
            className="link"
            onClick={() => {
              search("")
              pickDay("")
              void run(() => refresh({ ...emptyFilters, stage: terms.stage }, 0))
            }}
          >
            Очистить
          </button>
        )}
        <button className="secondary" disabled={busy}>
          Найти
        </button>
      </form>
      {page && (
        <div className="sales-tabs" aria-label="Статус заявки" role="group">
          {Object.entries(tabs).map(([id, label]) => (
            <button
              key={id}
              disabled={busy}
              aria-pressed={terms.stage === id}
              onClick={() => query(id as Group)}
            >
              {label}
              <span>{id === "all" ? total : page[id as Exclude<Group, "all">]}</span>
            </button>
          ))}
        </div>
      )}
      {!!page?.failed && (
        <p role="alert">
          Требуют повторной доставки · {page.failed}. Проверьте почту или подключение CRM и повторите
          отправку.
        </p>
      )}
      {page && !busy && !page.rows.length && (
        <p className="sales-empty">
          {terms.query || terms.day || terms.assigned !== "all" || terms.stage !== "all"
            ? "Нет подходящих заявок. Смените фильтр или очистите поиск."
            : "Заявок пока нет. Здесь появятся подтверждённые адреса и выбранное время просмотра."}
        </p>
      )}
      {page?.rows.map((row) => (
        <div key={row.id} className="staff-row">
          <div className="staff-grow">
            <strong>
              {row.unitId} · {localDate(row)}
            </strong>
            <span>
              {row.building} · {row.floor} эт.
            </span>
            <a
              className="sale-email"
              href={"mailto:" + encodeURIComponent(row.email).replace("%40", "@")}
            >
              {row.email}
            </a>
            <span>
              {stageName[row.stage]} · Заявка {row.id.slice(0, 10)}
            </span>
            {row.internal && (openSale(row) || row.assigneeEmail) && (
              <div className="sale-owner">
                <span>
                  {row.assignee === page.viewer
                    ? openSale(row)
                      ? "Вы отвечаете за показ"
                      : "Ответственный · Вы"
                    : row.assigneeEmail || "Без ответственного"}
                </span>
                {openSale(row) && (
                  <>
                    {!row.assignee && (
                      <button className="link" disabled={busy} onClick={() => assign(row, page.viewer)}>
                        Взять себе
                      </button>
                    )}
                    {row.assignee === page.viewer && (
                      <button className="link" disabled={busy} onClick={() => assign(row, null)}>
                        Вернуть в очередь
                      </button>
                    )}
                    {(page.team.length > 1 ||
                      (page.team.length > 0 && row.assignee && row.assignee !== page.viewer)) && (
                      <button className="link" disabled={busy} onClick={() => chooseAgent(row)}>
                        {row.assignee ? "Передать" : "Назначить"}
                      </button>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
          <div className="staff-hint">
            <b>{row.internal ? "В кабинете компании" : deliveryName[row.delivery]}</b>
            <span>{row.deliveredAt ? date(row.deliveredAt) : "Попыток " + row.attempts}</span>
            {row.deskNotice && <span>Менеджеру · {noticeStatus[row.deskNotice]}</span>}
            {row.buyerNotice && <span>Покупателю · {noticeStatus[row.buyerNotice]}</span>}
          </div>
          {(row.delivery === "failed" ||
            row.deskNotice === "failed" ||
            row.buyerNotice === "failed") && (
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
          <button
            className="secondary"
            disabled={busy || (!page.team.length && !!row.assignee && row.assignee !== page.viewer)}
            onClick={() => edit(row)}
          >
            Встреча
          </button>
        </div>
      ))}
      {page && page.total > limit && (
        <div className="sales-head">
          <button
            className="secondary"
            disabled={!page.offset || busy}
            onClick={() => void run(() => refresh(terms, Math.max(0, page.offset - limit)))}
          >
            Назад
          </button>
          <span>
            {page.offset + 1}–{page.offset + page.rows.length} из {page.total}
          </span>
          <button
            className="secondary"
            disabled={page.offset + limit >= page.total || busy}
            onClick={() => void run(() => refresh(terms, page.offset + limit))}
          >
            Дальше
          </button>
        </div>
      )}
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
      {picked && page && (
        <ChooseManager
          sale={picked}
          team={page.team}
          close={() => chooseAgent(undefined)}
          setAgent={(actor) => assign(picked, actor)}
        />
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
          {sale.building} · {sale.floor} эт.
          <br />
          {localDate(sale)} · {sale.email}
        </p>
        <p className="small">
          Заявка {sale.id}
          <br />
          {sale.internal
            ? "Принято в кабинете. Свяжитесь с покупателем для согласования встречи."
            : "CRM · " + (sale.crmId || deliveryName[sale.delivery])}
        </p>
        {sale.stage === "confirmed" && <AddMeeting row={sale} />}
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
