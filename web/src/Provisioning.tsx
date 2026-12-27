import { useState } from "react"
import { Check, Copy, ShieldCheck, UserRoundPlus, Users } from "lucide-react"
import { api } from "./api"
import { roleNames, type Role, type Board, type Change } from "./catalogTypes"

type Ticket = { id: string; email: string; expiresAt: string; role: Role }
type Created = Ticket & { code: string }
export type Invites = { enabled: boolean; pending: Ticket[] }
const access: Record<Role, string> = {
  admin: "Каталог, заявки, сотрудники, настройки и отчёты компании.",
  sales: "Заявки и согласованные схемы покупателей. Доступа к настройкам и каталогу нет.",
  editor: "Квартиры, правки и публикация планировок. Без доступа к заявкам и правам команды.",
  annotator: "Проверка выделенных примеров для распознавания планов.",
}

function InvitationCode({ ticket, done }: { ticket: Created; done: () => void }) {
  const [copied, mark] = useState(false)
  const [manual, select] = useState(false)
  return (
    <section className="staff-box invite-code">
      <h3>
        <ShieldCheck size={19} />
        Код приглашения
      </h3>
      <p>Передайте код лично сотруднику {ticket.email}. Он действует сутки и показывается один раз.</p>
      <input
        aria-label="Код для сотрудника"
        readOnly
        value={ticket.code}
        onFocus={(e) => e.target.select()}
        autoComplete="off"
      />
      <button
        className="primary"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(ticket.code)
            mark(true)
            select(false)
          } catch {
            select(true)
          }
        }}
      >
        {copied ? <Check size={17} /> : <Copy size={17} />}
        {copied ? "Скопировано" : "Скопировать код"}
      </button>
      {manual && <p role="status">Выделите код и скопируйте вручную.</p>}
      <p>
        Сотрудник входит на этот сайт по рабочей почте, вводит код в профиле и подключает приложение для
        аутентификации. При утере отмените приглашение и создайте новое.
      </p>
      <button className="secondary" onClick={done}>
        Закрыть код
      </button>
    </section>
  )
}

export function Provisioning({
  team,
  actor,
  apply,
  invites,
}: {
  team: Board["team"]
  actor: string
  apply: Change
  invites: Invites
}) {
  const [email, identify] = useState("")
  const [target, edit] = useState("")
  const [role, choose] = useState<Role | "">("editor")
  const [created, show] = useState<Created>()
  const existing = team.find((row) => row.actor === target)
  const inviting = !existing && invites.enabled
  const clear = () => {
    identify("")
    choose("editor")
    edit("")
    show(undefined)
  }
  const issued = created && invites.pending.some((row) => row.id === created.id)
  return (
    <div className="staff-columns">
      {created && issued ? (
        <InvitationCode ticket={created} done={clear} />
      ) : (
        <form
          className="staff-box"
          onSubmit={(e) => {
            e.preventDefault()
            if (!inviting && !role && !window.confirm("Закрыть доступ в кабинет для " + email + "?"))
              return
            if (
              role === "admin" &&
              !window.confirm("Дать полный доступ к управлению компанией для " + email + "?")
            )
              return
            apply(async () => {
              if (inviting) {
                const ticket = await api<Created>("/admin/staff-invites", "POST", { email, role })
                clear()
                show(ticket)
                return "Приглашение создано"
              }
              await api("/admin/access", "PUT", { email, role: role || null })
              clear()
              if (!role) return "Доступ отозван"
              return existing
                ? "Роль изменена. Сотруднику нужно заново подтвердить вход."
                : "Роль назначена. Передайте идентификатор оператору для настройки второго фактора."
            })
          }}
        >
          <h3>
            <UserRoundPlus size={19} />
            {existing ? "Изменить доступ" : inviting ? "Пригласить сотрудника" : "Назначить роль"}
          </h3>
          <p>
            {existing
              ? "Изменение прав завершит текущий доступ к кабинету."
              : inviting
                ? "Доступ откроется после проверки рабочей почты и подключения одноразовых кодов."
                : "Приглашения отключены. Сотруднику нужно заранее войти на сайт, а оператору подключить второй фактор."}
          </p>
          <label>
            Рабочая почта
            <input
              type="email"
              required
              readOnly={!!existing}
              value={email}
              placeholder="name@example.org"
              onChange={(e) => identify(e.target.value)}
            />
          </label>
          <label>
            Роль
            <select value={role} onChange={(e) => choose(e.target.value as Role | "")}>
              {Object.entries(roleNames).map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
              {!inviting && <option value="">Отозвать доступ</option>}
            </select>
          </label>
          <p>
            {role
              ? access[role]
              : "Рабочая роль и привязка к приложению будут удалены. Личные проекты сохранятся."}
          </p>
          <button className="primary" disabled={!!existing && role === existing.role}>
            {!role
              ? "Отозвать доступ"
              : existing
                ? "Сохранить роль"
                : inviting
                  ? "Создать приглашение"
                  : "Назначить роль"}
          </button>
          {existing && (
            <button type="button" className="secondary" onClick={clear}>
              Отменить
            </button>
          )}
        </form>
      )}
      <div className="staff">
        <div className="staff-box">
          <h3>
            <Users size={19} />
            Команда · {team.length}
          </h3>
          {team.map((person) => (
            <div className="staff-row" key={person.actor}>
              <div className="staff-grow">
                <strong>{person.email}</strong>
                <span>
                  {roleNames[person.role]}
                  {person.actor === actor ? " · Вы" : ""}
                </span>
                {!invites.enabled && <span>{person.actor}</span>}
              </div>
              {person.actor !== actor && person.email && (
                <button
                  className="link"
                  disabled={issued}
                  onClick={() => {
                    identify(person.email!)
                    choose(person.role)
                    edit(person.actor)
                  }}
                >
                  Изменить
                </button>
              )}
            </div>
          ))}
        </div>
        {(invites.enabled || invites.pending.length > 0) && (
          <div className="staff-box">
            <h3>Ожидают входа · {invites.pending.length}</h3>
            {!invites.pending.length && (
              <p>Здесь появятся приглашения, которые можно отменить до активации.</p>
            )}
            {invites.pending.map((ticket) => (
              <div key={ticket.id} className="staff-row">
                <div className="staff-grow">
                  <strong>{ticket.email}</strong>
                  <span>
                    {roleNames[ticket.role]} · до{" "}
                    {new Date(ticket.expiresAt).toLocaleString("ru-RU", {
                      dateStyle: "short",
                      timeStyle: "short",
                    })}
                  </span>
                </div>
                <button
                  className="link"
                  onClick={() => {
                    if (window.confirm("Отменить приглашение для " + ticket.email + "?"))
                      apply(async () => {
                        await api("/admin/staff-invites/" + ticket.id, "DELETE")
                        if (created?.id === ticket.id) clear()
                        return "Приглашение отменено"
                      })
                  }}
                >
                  Отменить приглашение
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
