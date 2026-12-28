import { useEffect, useRef, useState } from "react"
import {
  ChevronRight,
  FilePlus2,
  PenLine,
  RefreshCw,
  LayoutDashboard,
  Map,
  Building2,
  FileInput,
  ListChecks,
  History,
  CalendarClock,
  AppWindow,
  ChartNoAxesCombined,
  ScanLine,
  Activity,
  Users,
  Settings2,
  ClipboardCheck,
} from "lucide-react"
import { api } from "./api"
import { Modal } from "./ui"
import { PlanImport } from "./PlanImport"
import { PlanEditor } from "./PlanEditor"
import { useSource, type Underlay } from "./Source"
import type { PanelProps } from "./Staff"
import type { Board, Change, Setup, TypeInfo } from "./catalogTypes"
import { date, type Plan, type Session } from "./types"
import { Pilot } from "./Pilot"
import { Monthly } from "./Billing"
import { Models } from "./Models"
import { Monitor } from "./Monitor"
import { SalesList } from "./Visits"
import { Provisioning, type Invites } from "./Provisioning"
import { CatalogueImport, Inventory } from "./Inventory"

import { CompanyEditor } from "./CompanyEditor"
import { Launch, type LaunchStatus } from "./Launch"
import { CompanyStart } from "./CompanyStart"
import "./company.css"

export type Tab =
  | "Обзор"
  | "Запуск"
  | "Сотрудники"
  | "Виджет"
  | "Расходы"
  | "Модели"
  | "Состояние"
  | "Продажи"
  | "Планировки"
  | "Квартиры"
  | "Импорт"
  | "Ошибки"
  | "Журнал"
  | "Настройки"
const icons = {
  Обзор: LayoutDashboard,
  Запуск: ClipboardCheck,
  Планировки: Map,
  Квартиры: Building2,
  Импорт: FileInput,
  Ошибки: ListChecks,
  Журнал: History,
  Продажи: CalendarClock,
  Виджет: AppWindow,
  Расходы: ChartNoAxesCombined,
  Модели: ScanLine,
  Состояние: Activity,
  Сотрудники: Users,
  Настройки: Settings2,
}
type View = { type: TypeInfo; plan?: Plan; source?: Underlay }

export function Catalog({ user, run, busy, feedback, update, close, clearFeedback }: PanelProps) {
  const [data, store] = useState<Board>()
  const [tab, select] = useState<Tab>()
  const [setup, configure] = useState<Setup>()
  const [invites, listInvites] = useState<Invites>()
  const [reset, clear] = useState(0)
  const [launch, inspect] = useState<LaunchStatus>()
  const dirty = useRef(false)
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => {
      if (dirty.current) event.preventDefault()
    }
    window.addEventListener("beforeunload", protect)
    return () => window.removeEventListener("beforeunload", protect)
  }, [dirty])

  const scroll = useRef<HTMLDivElement>(null)
  const navigation = useRef<HTMLElement>(null)
  useEffect(() => {
    const menu = navigation.current
    if (!menu || !tab) return
    const reveal = () => {
      const active = menu.querySelector<HTMLElement>('button[aria-pressed="true"]')
      if (!active) return
      const area = menu.getBoundingClientRect()
      const box = active.getBoundingClientRect()
      if (box.left < area.left || box.right > area.right)
        menu.scrollLeft += (box.left + box.right - area.left - area.right) / 2
      if (box.top < area.top || box.bottom > area.bottom)
        menu.scrollTop += (box.top + box.bottom - area.top - area.bottom) / 2
    }
    const observer = new ResizeObserver(reveal)
    observer.observe(menu)
    reveal()
    return () => observer.disconnect()
  }, [tab])
  const leave = () => {
    if (dirty.current && !window.confirm("Есть несохранённые изменения. Выйти без сохранения?"))
      return false
    dirty.current = false
    return true
  }
  const go = (next: Tab) => {
    if (next === tab || busy || !leave()) return
    clearFeedback()
    if (next === "Запуск") {
      inspect(undefined)
      void run(() => reload(true))
    }
    select(next)
    scroll.current?.scrollTo(0, 0)
  }
  const admin = user.role === "admin"
  const [editing, edit] = useState<View>()
  const [publishing, publish] = useState<View>()
  const [stop, chooseStop] = useState<TypeInfo>()
  const [filter, search] = useState("")
  const reload = async (includeLaunch = tab === "Запуск") => {
    const [report, company, team, review] = await Promise.all([
      api<Board>("/admin"),
      admin ? api<Setup>("/admin/setup") : undefined,
      admin ? api<Invites>("/admin/staff-invites") : undefined,
      admin && includeLaunch ? api<LaunchStatus>("/admin/launch") : undefined,
    ])
    inspect(review)
    store(report)
    configure(company)
    listInvites(team)
    select((current) => current ?? (admin && !report.types.length ? "Обзор" : "Планировки"))
    if (
      (setup && company && setup.version !== company.version) ||
      report.revision !== user.catalogRevision ||
      (report.organization?.name && user.name !== report.organization.name)
    ) {
      update(await api<Session>("/session", "POST"))
    }
  }
  useEffect(() => {
    void run(reload)
  }, [])
  const apply: Change = (work) =>
    void run(async () => {
      const status = await work()
      await reload()
      return status
    })
  const refresh = () => {
    if (leave()) {
      clear((value) => value + 1)
      void run(reload)
    }
  }
  const open = (type: TypeInfo, review = false) =>
    void run(async () => {
      const plan = await api<Plan>("/admin/plans/" + type.typeId)
      if (type.currentId !== plan.id) throw Error("План изменился. Обновите список перед правкой.")
      if (review) publish({ type, plan })
      else {
        const source = plan.calibration
          ? await api<Underlay>("/plans/" + plan.id + "/source", "GET", undefined, "catalog")
          : undefined
        edit({ type, plan: plan.rooms.length ? plan : undefined, source })
      }
    })
  const tabs: Tab[] = ["Планировки", "Квартиры", "Импорт", "Ошибки", "Журнал"]
  if (admin) {
    tabs.unshift("Обзор", "Запуск")
    tabs.push("Продажи", "Виджет", "Расходы", "Модели", "Состояние", "Сотрудники", "Настройки")
  }
  const list = data?.types.filter((t) =>
    [t.typeId, t.title, t.source].join(" ").toLowerCase().includes(filter.trim().toLowerCase()),
  )
  return (
    <>
      <Modal
        title={"Кабинет · " + user.name}
        wide
        onClose={() => {
          if (leave()) close()
        }}
      >
        <div className="staff cabinet">
          <nav ref={navigation} className="cabinet-nav" aria-label="Разделы кабинета">
            {tabs.map((name) => {
              const Icon = icons[name]
              return (
                <button
                  key={name}
                  onClick={() => go(name)}
                  aria-pressed={name === tab}
                  disabled={busy || !data}
                >
                  <Icon size={17} strokeWidth={1.8} />
                  {name}
                  {name === "Ошибки" && data?.openIssues ? <span>{data.openIssues}</span> : null}
                </button>
              )
            })}
            <button
              type="button"
              className="cabinet-refresh"
              aria-label="Обновить кабинет"
              title="Обновить"
              disabled={busy}
              onClick={refresh}
            >
              <RefreshCw size={17} />
              Обновить
            </button>
          </nav>
          <div className="cabinet-content" ref={scroll}>
            <div className="cabinet-feedback">{feedback}</div>
            {data && (
              <fieldset disabled={busy}>
                {tab === "Обзор" && setup && (
                  <CompanyStart setup={setup} data={data} go={go} org={user.org} />
                )}
                {tab === "Запуск" &&
                  launch &&
                  setup &&
                  (launch.context.catalogRevision === data.revision &&
                  launch.context.settingsVersion === setup.version ? (
                    <Launch
                      key={launch.context.version + "-" + reset}
                      status={launch}
                      board={data}
                      go={go}
                      run={run}
                      apply={apply}
                      dirty={dirty}
                    />
                  ) : (
                    <p role="alert">Настройки или каталог изменились. Обновите кабинет.</p>
                  ))}
                {tab === "Планировки" && (
                  <>
                    <div className="staff-stats">
                      <div>
                        <b>{data.types.length}</b> Типы планов
                      </div>
                      <div>
                        <b>{data.types.reduce((n, t) => n + (t.publishedId ? t.available : 0), 0)}</b>{" "}
                        Квартиры в продаже
                      </div>
                      <div>
                        <b>{data.searches}</b> Поиски
                      </div>
                      <div>
                        <b>{data.verified}</b> Подтверждения
                      </div>
                    </div>
                    <div className="staff-pair">
                      <input
                        type="search"
                        aria-label="Найти тип"
                        placeholder="Найти тип, название или источник"
                        value={filter}
                        onChange={(e) => search(e.target.value)}
                      />
                      <button className="primary" onClick={() => go("Импорт")}>
                        <FilePlus2 size={17} />
                        Импортировать
                      </button>
                    </div>
                    {!list?.length && (
                      <p>
                        {data.types.length
                          ? "Проверьте поисковый запрос"
                          : "Добавьте квартиру в разделе «Квартиры» или импортируйте CSV."}
                      </p>
                    )}
                    {list?.map((type) => (
                      <div key={type.typeId} className="staff-row">
                        <div className="staff-grow">
                          <strong>{type.title}</strong>
                          <span>
                            {type.typeId} · {type.source} · Свободно {type.available} из {type.quantity}
                          </span>
                        </div>
                        <div className="staff-hint">
                          <b>
                            {type.stopped
                              ? "Снят с публикации"
                              : type.currentId === type.publishedId
                                ? "В каталоге"
                                : type.checked
                                  ? "На проверке"
                                  : "Черновик"}
                          </b>
                          <span>{type.currentId.slice(0, 12)}</span>
                        </div>
                        <button className="secondary" onClick={() => open(type)}>
                          <PenLine size={16} />
                          Изменить
                        </button>
                        {type.checked && (
                          <button className="link" onClick={() => edit({ type })}>
                            Заменить
                          </button>
                        )}
                        {type.publishedId && user.role === "admin" && (
                          <button className="link" onClick={() => chooseStop(type)}>
                            Снять с публикации
                          </button>
                        )}
                        {!type.stopped && type.currentId !== type.publishedId && type.checked && (
                          <button className="primary" onClick={() => open(type, true)}>
                            Проверить <ChevronRight size={16} />
                          </button>
                        )}
                      </div>
                    ))}
                  </>
                )}
                {tab === "Импорт" && (
                  <CatalogueImport data={data} apply={apply} clearFeedback={clearFeedback} />
                )}
                {tab === "Квартиры" && <Inventory data={data} apply={apply} />}
                {tab === "Ошибки" && (
                  <>
                    <p>
                      {data.openIssues
                        ? "Назначьте ответственного и загрузите исправленные строки перед закрытием."
                        : "Все ошибки разобраны."}
                    </p>
                    {data.issues.map((problem) => {
                      const assign = (assignee: string, resolve = false) =>
                        apply(async () => {
                          await api("/admin/issues/" + problem.id, "PUT", { assignee, resolve })
                          return resolve ? "Задача закрыта" : "Исполнитель назначен"
                        })
                      return (
                        <div className="staff-row" key={problem.id}>
                          <div className="staff-grow">
                            <strong>{problem.detail}</strong>
                            <span>
                              Строка {problem.rowNo} · {problem.batch?.slice(0, 8) || "Изменения по API"}
                            </span>
                          </div>
                          <select
                            aria-label={"Ответственный за строку " + problem.rowNo}
                            value={problem.assignee}
                            onChange={(e) => assign(e.target.value)}
                          >
                            {data.team
                              .filter((person) => ["admin", "editor"].includes(person.role))
                              .map((person) => (
                                <option key={person.actor} value={person.actor}>
                                  {person.actor === user.actor
                                    ? "Я"
                                    : person.email || person.actor.slice(0, 12)}
                                </option>
                              ))}
                          </select>
                          <button className="secondary" onClick={() => assign(problem.assignee, true)}>
                            Решено
                          </button>
                        </div>
                      )
                    })}
                  </>
                )}
                {tab === "Журнал" && (
                  <>
                    <h3>Публикации</h3>
                    {!data.publications.length && <p>Пока нет публикаций сотрудников.</p>}
                    {data.publications.map((v) => (
                      <div className="staff-row" key={v.planId}>
                        <strong>
                          {v.typeId} · {v.source}
                        </strong>
                        <span>
                          {v.oldId?.slice(0, 10) || "Первая версия"} → {v.planId.slice(0, 10)}
                        </span>
                        <span>{v.actor.slice(0, 10)}</span>
                        <span>{date(v.publishedAt)}</span>
                      </div>
                    ))}
                    <h3>Последние действия</h3>
                    {data.events.map((event, i) => (
                      <div className="staff-row" key={i}>
                        <strong>{event.action}</strong>
                        <span>{event.subject.slice(0, 12)}</span>
                        <span>{event.actor.slice(0, 12)}</span>
                        <span>{date(event.occurredAt)}</span>
                      </div>
                    ))}
                  </>
                )}
                {tab === "Продажи" && <SalesList run={run} busy={busy} />}
                {tab === "Виджет" && data.organization && (
                  <Pilot
                    org={user.org}
                    domains={data.organization.domains}
                    run={run}
                    revision={data.revision}
                    reload={reload}
                  />
                )}
                {tab === "Расходы" && <Monthly run={run} />}
                {tab === "Модели" && <Models run={run} reload={reload} />}
                {tab === "Состояние" && <Monitor run={run} />}
                {tab === "Настройки" && setup && (
                  <CompanyEditor
                    key={setup.version + "-" + reset}
                    setup={setup}
                    team={data.team}
                    apply={apply}
                    run={run}
                    dirty={dirty}
                  />
                )}
                {tab === "Сотрудники" && invites && (
                  <Provisioning invites={invites} team={data.team} actor={user.actor} apply={apply} />
                )}
              </fieldset>
            )}
          </div>
        </div>
      </Modal>
      {stop?.publishedId && data && (
        <Modal title="Снять план с публикации?" onClose={() => chooseStop(undefined)}>
          <div className="form">
            <strong>
              {stop.title} · {stop.typeId} · {stop.publishedId}
            </strong>
            <p>
              Квартиры этого типа исчезнут из поиска. Сохранённые варианты станут архивными. Чтобы
              вернуть тип в выдачу, проверьте и опубликуйте новую версию.
            </p>
            <button
              className="primary"
              disabled={busy}
              onClick={() => {
                chooseStop(undefined)
                apply(async () => {
                  const result = await api<{ recalculations: number }>(
                    "/admin/publications/stop",
                    "POST",
                    { planId: stop.publishedId, expectedCatalog: data.revision },
                  )
                  return (
                    "План снят с публикации. Поставлено пересчётов в очередь · " + result.recalculations
                  )
                })
              }}
            >
              Снять и пересчитать
            </button>
            <button className="secondary" onClick={() => chooseStop(undefined)}>
              Отмена
            </button>
          </div>
        </Modal>
      )}
      {editing && data && (
        <PlanImport
          recognition={!!user.recognitionEnabled}
          workspace={{
            assets: data.drawings.filter((d) => d.typeId === editing.type.typeId).map((d) => d.asset),
          }}
          project="catalog"
          owner={user.role === "admin"}
          signedIn={true}
          catalog={editing.type}
          initial={editing.plan}
          metadata={editing.source}
          close={() => {
            edit(undefined)
            refresh()
          }}
          saved={() => {
            edit(undefined)
            apply(async () => "Версия сохранена. Проверьте её перед публикацией.")
          }}
        />
      )}
      {publishing?.plan && (
        <Publication
          type={publishing.type}
          plan={publishing.plan}
          close={() => publish(undefined)}
          save={(body) => {
            publish(undefined)
            apply(async () => {
              const outcome = await api<{ recalculations: number }>("/admin/publications", "POST", body)
              return "Версия в каталоге. В очереди пересчёта " + outcome.recalculations
            })
          }}
        />
      )}
    </>
  )
}

function Publication({
  type,
  plan,
  close,
  save,
}: {
  type: TypeInfo
  plan: Plan
  close: () => void
  save: (data: object) => void
}) {
  const underlay = useSource(plan, "catalog", !!plan.calibration)
  return (
    <Modal title="Проверка перед публикацией" wide onClose={close}>
      <div className="import-grid">
        <div className="manual-preview">
          <PlanEditor plan={plan} inline source={underlay.layer} />
        </div>
        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault()
            save({
              revision: type.currentId,
              expectedPublished: type.publishedId,
              source: type.source,
              measurementsChecked: true,
              publishAllowed: true,
              displayAllowed: true,
            })
          }}
        >
          <h3>{plan.title}</h3>
          <p>
            {type.typeId} · {type.source} · Допуск {plan.toleranceMm} мм
          </p>
          <p>
            {plan.calibration
              ? "Масштаб " +
                plan.calibration.xMmPx.toFixed(3) +
                " × " +
                plan.calibration.yMmPx.toFixed(3) +
                " мм/пикс."
              : "Размеры введены вручную в миллиметрах."}
          </p>
          {underlay.error && <p role="alert">{underlay.error}</p>}
          <label className="check">
            <input type="checkbox" required />
            Сверены масштаб, контуры и проёмы
          </label>
          <label className="check">
            <input type="checkbox" required />
            Имею право опубликовать план
          </label>
          <label className="check">
            <input type="checkbox" required />
            Разрешён показ в каталоге
          </label>
          <p className="note small">
            Старые версии останутся в истории. Изменённые планировки пересчитаются автоматически.
          </p>
          <button className="primary" disabled={!!plan.calibration && !underlay.layer}>
            Опубликовать
          </button>
        </form>
      </div>
    </Modal>
  )
}
