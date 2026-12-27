import { useState } from "react"
import { CompanyLinks } from "./Brand"
import {
  Clock3,
  Copy,
  History,
  LogOut,
  Mail,
  MessageSquare,
  Plus,
  Send,
  Trash2,
  Users,
} from "lucide-react"
import { api, message } from "./api"
import { Badge, Busy, Modal, Notice } from "./ui"
import { date, size, type Session, type Snapshot, type Workspace, type Started } from "./types"
import { PlanEditor } from "./PlanEditor"
import { JoinTeam } from "./JoinTeam"
import { Wallet } from "./Payments"

export function Profile({
  info,
  keepDraft,
  joined,
  onClose,
  logout,
}: {
  info: Session
  keepDraft: boolean
  joined: (info: Session) => void
  onClose: () => void
  logout: () => void
}) {
  const [email, setEmail] = useState("")
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState("")
  return (
    <Modal title={info.email ? "Мой профиль" : "Вход по почте"} onClose={onClose}>
      {info.email ? (
        <div className="form">
          <p>{info.email}</p>
          {info.staffInvited && <JoinTeam name={info.name} joined={joined} />}
          <p>Сохранённые проекты доступны на других устройствах по ссылке из письма.</p>
          <Wallet />
          <CompanyLinks brand={info.site?.brand} />
          <button className="secondary" onClick={logout}>
            <LogOut size={17} />
            Выйти
          </button>
        </div>
      ) : sent ? (
        <div className="empty">
          <Mail />
          <h3>Проверьте почту</h3>
          <p>Отправили одноразовую ссылку на {email}. Она действует 15 минут.</p>
        </div>
      ) : (
        <form
          className="form"
          onSubmit={async (e) => {
            e.preventDefault()
            setBusy(true)
            setError("")
            try {
              await api("/auth/email", "POST", { email, ...(keepDraft && { keepDraft }) })
              setSent(true)
            } catch (e) {
              setError(message(e))
            } finally {
              setBusy(false)
            }
          }}
        >
          <p className="sub">Сохраните проект между устройствами. Без входа файлы хранятся 24 часа.</p>
          <label>
            Электронная почта
            <input
              type="email"
              placeholder="name@example.com"
              autoComplete="email"
              value={email}
              required
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <CompanyLinks brand={info.site?.brand} documentsOnly />
          {error && <p role="alert">{error}</p>}
          <button className="primary" disabled={busy}>
            {busy ? (
              <Busy text="Отправка" />
            ) : (
              <>
                <Mail size={18} />
                Получить ссылку
              </>
            )}
          </button>
        </form>
      )}
    </Modal>
  )
}

export function Share({
  view,
  project,
  workspace,
  refresh,
  close,
}: {
  view: Snapshot
  project: string
  workspace: Workspace
  refresh: () => Promise<void>
  close: () => void
}) {
  const [hours, setHours] = useState(24)
  const [url, setUrl] = useState("")
  const [latest, setLatest] = useState("")
  const [error, setError] = useState("")
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  return (
    <Modal title="Поделиться планом" onClose={close}>
      <div className="form">
        <p>
          Получатель увидит план, расстановку и размеры. Исходный файл, история и комментарии останутся в
          проекте.
        </p>
        <Notice />
        {!url ? (
          <>
            <label>
              Срок действия
              <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
                <option value={1}>Один час</option>
                <option value={24}>Сутки</option>
                <option value={168}>Неделя</option>
              </select>
            </label>
            <button
              className="primary"
              disabled={busy}
              onClick={async () => {
                setBusy(true)
                try {
                  const share = await api<{ id: string; url: string }>(
                    "/shares",
                    "POST",
                    { layoutId: view.id, hours },
                    project,
                  )
                  setUrl(share.url)
                  setLatest(share.id)
                  await refresh()
                } catch (error) {
                  setError(message(error))
                } finally {
                  setBusy(false)
                }
              }}
            >
              Создать ссылку
            </button>
          </>
        ) : (
          <>
            <label>
              Ссылка только для чтения
              <input value={url} readOnly onFocus={(e) => e.target.select()} />
            </label>
            <button
              className="secondary"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(url)
                  setCopied(true)
                } catch {
                  setError("Выделите ссылку и скопируйте вручную.")
                }
              }}
            >
              <Copy size={17} />
              {copied ? "Скопировано" : "Скопировать"}
            </button>
          </>
        )}
        {workspace.shares
          .filter((s) => s.layoutId === view.id)
          .map((s) => (
            <div key={s.id} className="line">
              <Clock3 size={16} />
              До {date(s.expiresAt)}
              <button
                className="link"
                onClick={async () => {
                  try {
                    await api("/shares/" + s.id, "DELETE", undefined, project)
                    if (s.id === latest) {
                      setUrl("")
                      setCopied(false)
                    }
                    await refresh()
                  } catch (e) {
                    setError(message(e))
                  }
                }}
              >
                Отозвать
              </button>
            </div>
          ))}
        {error && <p role="alert">{error}</p>}
      </div>
    </Modal>
  )
}

export function Compare({
  one,
  two,
  close,
  choose,
}: {
  one: Snapshot
  two: Snapshot
  close: () => void
  choose: (id: string) => void
}) {
  return (
    <Modal title="Сравнение вариантов" onClose={close} wide>
      <div className="comparison">
        {[one, two].map((view) => (
          <section key={view.id}>
            <h3>{view.plan.title}</h3>
            <div className="comparison-plan">
              <PlanEditor
                plan={view.plan}
                result={view}
                positions={view.positions}
                items={view.furniture.items}
                inline
              />
            </div>
            <div className="line">
              <Badge status={view.status} />
              {view.stale ? "Архивная версия" : date(view.createdAt)}
            </div>
            <p>
              По плану <b>{view.clearanceMm ? size(view.clearanceMm.nominal) + " см" : "—"}</b> · С
              допуском <b>{view.clearanceMm ? size(view.clearanceMm.lowerBound) + " см" : "—"}</b>
            </p>
            {view.furniture.items.map((i) => (
              <p key={i.id}>
                {i.name} · {size(i.widthMm)} × {size(i.depthMm)} см
              </p>
            ))}
            <button className="secondary full" onClick={() => choose(view.id)}>
              Открыть вариант
            </button>
          </section>
        ))}
      </div>
    </Modal>
  )
}

export function Projects({
  info,
  project,
  workspace,
  view,
  close,
  open,
  compare,
  change,
  refresh,
  load,
  plan,
  login,
}: {
  info: Session
  project: string
  workspace: Workspace
  view: Snapshot | null
  close: () => void
  open: (id: string) => void
  compare: (id: string) => void
  change: (id?: string) => Promise<void>
  refresh: () => Promise<void>
  load: (id: string) => void
  plan: (ids: string[]) => void
  login: () => void
}) {
  const [tab, setTab] = useState<"history" | "comments" | "people" | "plans">("history")
  const [create, setCreate] = useState(false)
  const [name, setName] = useState("")
  const [remove, setRemove] = useState(false)
  const [body, setBody] = useState("")
  const [objectId, setObject] = useState(view?.furniture.items[0]?.id || "")
  const [email, setEmail] = useState("")
  const [role, setRole] = useState("viewer")
  const [notification, show] = useState("")
  const [selected, select] = useState<string[]>([])
  const current = info.projects.find((p) => p.id === project)
  const execute = async (task: () => Promise<void>) => {
    try {
      show("")
      await task()
    } catch (e) {
      show(message(e))
    }
  }
  const versions = workspace.layouts.filter((l) => !view || l.planId === view.plan.id)
  return (
    <Modal title="Мои проекты" onClose={close} wide>
      <div className="project-grid">
        <div className="project-menu">
          {info.projects.map((p) => (
            <button
              key={p.id}
              className={p.id === project ? "current" : ""}
              onClick={() =>
                execute(async () => {
                  await change(p.id)
                  close()
                })
              }
            >
              {p.name}
              <small>
                {p.expiresAt
                  ? "До " + date(p.expiresAt)
                  : { owner: "Владелец", editor: "Редактор", viewer: "Просмотр" }[p.role]}
              </small>
            </button>
          ))}
          {create ? (
            <form
              className="form"
              onSubmit={(e) => {
                e.preventDefault()
                execute(async () => {
                  const data = await api<Started>("/projects", "POST", { name })
                  await change(data.id)
                  close()
                })
              }}
            >
              <input
                autoFocus
                aria-label="Название проекта"
                placeholder="Название"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
              <button className="primary">Создать</button>
            </form>
          ) : (
            <button className="link" onClick={() => setCreate(true)}>
              <Plus size={16} />
              Новый проект
            </button>
          )}
          {!info.email && (
            <button className="secondary" onClick={login}>
              Войти и сохранить
            </button>
          )}
          {current?.role === "owner" && !remove && (
            <button className="link danger" onClick={() => setRemove(true)}>
              <Trash2 size={15} />
              Удалить проект
            </button>
          )}
          {remove && (
            <div className="form">
              <p>
                Все файлы, ссылки и версии будут удалены. Запланированные просмотры отменим и передадим
                запрос на удаление контакта в CRM.
              </p>
              <button
                className="secondary danger"
                onClick={() =>
                  execute(async () => {
                    await api("/project", "DELETE", undefined, project)
                    localStorage.removeItem("spacefit-draft-" + project)
                    await change()
                    close()
                  })
                }
              >
                Подтвердить удаление
              </button>
              <button className="link" onClick={() => setRemove(false)}>
                Отменить
              </button>
            </div>
          )}
        </div>
        <div className="project-main">
          <div className="tabs">
            <button aria-pressed={tab === "history"} onClick={() => setTab("history")}>
              <History size={16} />
              История
            </button>
            <button aria-pressed={tab === "plans"} onClick={() => setTab("plans")}>
              Планы
            </button>
            <button aria-pressed={tab === "comments"} onClick={() => setTab("comments")}>
              <MessageSquare size={16} />
              Заметки
            </button>
            <button aria-pressed={tab === "people"} onClick={() => setTab("people")}>
              <Users size={16} />
              Доступ
            </button>
          </div>
          {notification && (
            <p role="status" className="notice">
              {notification}
            </p>
          )}
          {tab === "history" && (
            <>
              <h3>Версии выбранного плана</h3>
              {!versions.length && (
                <p className="small">Здесь появятся сохранённые результаты поиска.</p>
              )}
              {versions.map((r) => (
                <div className="history" key={r.id}>
                  <button className="history-info" onClick={() => open(r.id)}>
                    <strong>
                      {r.title} · {r.clearanceMm ? size(r.clearanceMm.lowerBound) + " см" : "—"}
                    </strong>
                    <span>
                      {date(r.createdAt)} {r.stale ? "· Архивная" : ""}
                    </span>
                    <Badge status={r.status} />
                  </button>
                  {view && view.id !== r.id ? (
                    <button className="link" onClick={() => compare(r.id)}>
                      Сравнить
                    </button>
                  ) : (
                    <span className="small">Открыта</span>
                  )}
                </div>
              ))}
              <h3>Наборы мебели</h3>
              {workspace.furniture.map((f, index) => (
                <div className="line" key={f.id}>
                  <span>
                    № {workspace.furniture.length - index} · {f.items.length} шт. ·{" "}
                    {f.items.map((i) => size(i.depthMm)).join(" / ")} см
                  </span>
                  <button className="link" onClick={() => load(f.id)}>
                    Применить
                  </button>
                </div>
              ))}
            </>
          )}
          {tab === "plans" && (
            <>
              <h3>Свои планировки</h3>
              {!workspace.plans.length && (
                <p>Нажмите «Загрузить план» и добавьте чертёж или введите размеры вручную.</p>
              )}
              {workspace.plans.map((p) => (
                <label key={p.id} className="check">
                  <input
                    type="checkbox"
                    checked={selected.includes(p.id)}
                    onChange={() =>
                      select(
                        selected.includes(p.id)
                          ? selected.filter((id) => id !== p.id)
                          : [...selected, p.id],
                      )
                    }
                  />
                  {p.title} · {p.id.slice(0, 7)} · {p.checked ? "Проверен" : "Черновик"}
                </label>
              ))}
              {!!selected.length && (
                <button className="primary" onClick={() => plan(selected)}>
                  Сравнить выбранные
                </button>
              )}
              <h3>История всех расчётов</h3>
              {workspace.layouts.map((r) => (
                <button key={r.id} className="line history-open" onClick={() => open(r.id)}>
                  {r.title} · {date(r.createdAt)}
                  <Badge status={r.status} />
                </button>
              ))}
            </>
          )}
          {tab === "comments" && view && (
            <>
              {current?.role !== "viewer" && (
                <form
                  className="form"
                  onSubmit={(e) => {
                    e.preventDefault()
                    execute(async () => {
                      await api("/comments", "POST", { body, objectId, layoutId: view.id }, project)
                      setBody("")
                      await refresh()
                    })
                  }}
                >
                  <label>
                    Предмет или комната
                    <select value={objectId} onChange={(e) => setObject(e.target.value)}>
                      {[...view.furniture.items, ...view.plan.rooms].map((i) => (
                        <option key={i.id} value={i.id}>
                          {i.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Комментарий
                    <textarea
                      value={body}
                      required
                      maxLength={1000}
                      onChange={(e) => setBody(e.target.value)}
                    />
                  </label>
                  <button className="secondary">Добавить заметку</button>
                </form>
              )}
              {workspace.comments
                .filter((c) => c.layoutId === view.id)
                .map((c) => (
                  <div className="history-info" key={c.id}>
                    <small>
                      {date(c.createdAt)} · {c.objectId}
                    </small>
                    <p>{c.body}</p>
                  </div>
                ))}
            </>
          )}
          {tab === "comments" && !view && <p>Сначала откройте результат.</p>}
          {tab === "people" &&
            (current?.role !== "owner" ? (
              <p>Доступом управляет владелец проекта.</p>
            ) : !info.email ? (
              <button className="secondary" onClick={login}>
                Войти для приглашения
              </button>
            ) : (
              <form
                className="form"
                onSubmit={(e) => {
                  e.preventDefault()
                  execute(async () => {
                    await api("/invitations", "POST", { email, role }, project)
                    setEmail("")
                    show("Приглашение отправлено. Оно действует 7 дней.")
                  })
                }}
              >
                <label>
                  Почта участника
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                  />
                </label>
                <label>
                  Права
                  <select value={role} onChange={(e) => setRole(e.target.value)}>
                    <option value="viewer">Просмотр</option>
                    <option value="editor">Редактирование</option>
                  </select>
                </label>
                <button className="primary">
                  <Send size={17} />
                  Пригласить
                </button>
              </form>
            ))}
        </div>
      </div>
    </Modal>
  )
}
