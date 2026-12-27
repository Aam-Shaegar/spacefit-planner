import "./staff.css"
import { useEffect, useState, type ReactNode } from "react"
import { ShieldCheck } from "lucide-react"
import { api, message, RequestError } from "./api"
import { Busy, Modal } from "./ui"
import { Sales } from "./Visits"
import { Catalog } from "./Catalog"
import { ManualFields } from "./PlanImport"
import { PlanEditor } from "./PlanEditor"
import type { Measurements } from "./Source"
import type { Plan, Session } from "./types"

type Props = { user: Session; update: (user: Session) => void; close: () => void }
export type StaffAction = (work: () => Promise<string | void>) => Promise<void>
export type PanelProps = {
  user: Session
  run: StaffAction
  busy: boolean
  close: () => void
  update: (user: Session) => void
  feedback: ReactNode
  clearFeedback: () => void
}
export function Staff({ user, update, close }: Props) {
  const [code, setCode] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [success, notify] = useState("")
  const [valid, validate] = useState(
    user.elevated && (!user.elevatedUntil || Date.parse(user.elevatedUntil) > Date.now()),
  )
  const [mounted, mount] = useState(valid)
  useEffect(() => {
    if (valid && !busy) mount(true)
  }, [valid, busy])
  useEffect(() => {
    if (!valid || !user.elevatedUntil) return
    const handle = window.setTimeout(
      () => validate(false),
      Math.max(0, Date.parse(user.elevatedUntil) - Date.now()),
    )
    return () => window.clearTimeout(handle)
  }, [user.elevatedUntil, valid])
  const leave = () => {
    if (!mounted || window.confirm("Выйти из кабинета? Несохранённые изменения будут потеряны.")) close()
  }
  const run: StaffAction = async (work) => {
    if (busy) return
    setBusy(true)
    setError("")
    notify("")
    try {
      const done = await work()
      if (done) notify(done)
    } catch (e) {
      setError(message(e))
      if (e instanceof RequestError && e.status === 403 && valid) {
        const info = await api<Session>("/session", "POST").catch(() => null)
        if (info) {
          update(info)
          validate(info.elevated)
        }
      }
    } finally {
      setBusy(false)
    }
  }
  const feedback = (
    <>
      {busy && <Busy text="Обновляем данные" />}
      {error && <p role="alert">{error}</p>}
      {success && (
        <p className="staff-done" role="status">
          {success}
        </p>
      )}
    </>
  )
  const signin = !valid && (
    <Modal title={mounted ? "Подтвердите доступ" : "Вход в кабинет"} onClose={leave}>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault()
          void run(async () => {
            await api("/auth/factor", "POST", { code })
            setCode("")
            const next = await api<Session>("/session", "POST")
            update(next)
            validate(next.elevated)
            if (mounted && next.elevated)
              return "Доступ восстановлен. Проверьте данные и повторите незавершённое действие."
          })
        }}
      >
        <p>
          Для работы в организации «{user.name}» введите шестизначный код из приложения для
          аутентификации. Доступ действует 15 минут.
        </p>
        {mounted && (
          <p>Кабинет временно заблокирован. После подтверждения вы вернётесь к открытой форме.</p>
        )}
        <label>
          Одноразовый код
          <input
            autoComplete="one-time-code"
            inputMode="numeric"
            pattern="[0-9]{6}"
            maxLength={6}
            required
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </label>
        {feedback}
        <button className="primary" disabled={busy || code.length !== 6}>
          <ShieldCheck size={18} /> Подтвердить вход
        </button>
      </form>
    </Modal>
  )
  const clearFeedback = () => {
    setError("")
    notify("")
  }
  const props = { user, run, busy, close, update, feedback, clearFeedback }
  return (
    <>
      <div className={valid ? "staff-access" : "staff-access locked"} inert={!valid}>
        {mounted &&
          (user.role === "sales" ? (
            <Sales {...props} />
          ) : user.role === "annotator" ? (
            <Annotations {...props} />
          ) : (
            <Catalog {...props} />
          ))}
      </div>
      {signin}
    </>
  )
}

type Sample = {
  planId: string
  project: string
  state: "pending" | "annotated"
  annotator: string | null
}
type Example = Sample & { plan: Plan; measures: Measurements; widthPx: number; heightPx: number }

function Annotations({ user, run, busy, feedback, close }: PanelProps) {
  const [rows, load] = useState<Sample[]>([])
  const [current, select] = useState<Example>()
  const reload = async () => load(await api<Sample[]>("/admin/annotations"))
  useEffect(() => {
    void run(reload)
  }, [])
  const act = (action: string) =>
    void run(async () => {
      if (!current) return
      await api("/admin/annotations", "POST", {
        project: current.project,
        planId: current.planId,
        action,
        geometry: action === "annotated" ? current.plan : undefined,
      })
      select(undefined)
      await reload()
      return action === "annotated" ? "Версия передана второму специалисту" : "Решение записано"
    })
  return (
    <Modal title="Проверка разметки" wide onClose={close}>
      <div className="staff">
        {feedback}
        {current ? (
          <div className="import-grid">
            <div className="manual-preview">
              <PlanEditor
                plan={current.plan}
                inline
                source={{
                  widthPx: current.widthPx,
                  heightPx: current.heightPx,
                  url: "/api/v1/admin/annotations/" + current.project + "/" + current.planId + "/page",
                }}
              />
            </div>
            <div className="form">
              <button className="link" onClick={() => select(undefined)}>
                К очереди
              </button>
              <h3>{current.plan.title}</h3>
              <p>
                {current.widthPx} × {current.heightPx} пикселей · Допуск {current.plan.toleranceMm} мм
              </p>
              {current.measures.marks.map((mark, i) => (
                <div className="staff-row" key={i}>
                  <span>
                    {mark.start.join(", ")} → {mark.end.join(", ")} пикс.
                  </span>
                  <strong>{mark.lengthMm} мм</strong>
                </div>
              ))}
              <p>
                Проверьте контуры, двери, подписи, окна и препятствия. Спорные или неполные примеры
                исключите из обучения.
              </p>
              {current.state === "pending" ? (
                <>
                  <details>
                    <summary>Исправить разметку</summary>
                    <ManualFields plan={current.plan} change={(plan) => select({ ...current, plan })} />
                  </details>
                  <button className="primary" disabled={busy} onClick={() => act("annotated")}>
                    Передать на проверку
                  </button>
                </>
              ) : current.annotator === user.actor ? (
                <p>Ожидает независимой проверки</p>
              ) : (
                <>
                  <button className="primary" disabled={busy} onClick={() => act("approved")}>
                    Одобрить разметку
                  </button>
                  <button className="secondary" disabled={busy} onClick={() => act("rejected")}>
                    Исключить из выборки
                  </button>
                </>
              )}
            </div>
          </div>
        ) : rows.length ? (
          rows.map((row) => (
            <button
              key={row.project + row.planId}
              className="staff-row"
              onClick={() =>
                void run(async () =>
                  select(await api<Example>("/admin/annotations/" + row.project + "/" + row.planId)),
                )
              }
            >
              <strong>План {row.planId.slice(0, 10)}</strong>
              {row.state === "pending" ? "Проверить правки" : "Независимая проверка"}
            </button>
          ))
        ) : (
          !busy && <p>Нет ожидающих проверки версий с разрешением на обучение.</p>
        )}
      </div>
    </Modal>
  )
}
