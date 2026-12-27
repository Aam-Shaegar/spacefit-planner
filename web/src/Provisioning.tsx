import { useState } from "react"
import { api } from "./api"
import { roleNames, type Role, type Board, type Change } from "./catalogTypes"

export function Provisioning({
  team,
  actor,
  apply,
}: {
  team: Board["team"]
  actor: string
  apply: Change
}) {
  const [email, identify] = useState("")
  const [role, choose] = useState<Role | "">("editor")
  return (
    <div className="staff-columns">
      <form
        className="staff-box"
        onSubmit={(e) => {
          e.preventDefault()
          apply(async () => {
            await api("/admin/access", "PUT", { email, role: role || null })
            identify("")
            return role
              ? "Роль назначена. Передайте технический идентификатор администратору второго фактора."
              : "Доступ отозван"
          })
        }}
      >
        <h3>Сотрудники</h3>
        <p>
          Сотруднику нужно войти по почте на сайте этой организации. У каждой роли свой доступ и
          обязательный второй фактор.
        </p>
        <label>
          Электронная почта
          <input type="email" required value={email} onChange={(e) => identify(e.target.value)} />
        </label>
        <label>
          Роль
          <select value={role} onChange={(e) => choose(e.target.value as Role | "")}>
            {Object.entries(roleNames).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
            <option value="">Отозвать доступ</option>
          </select>
        </label>
        <button className="secondary">{role ? "Назначить роль" : "Отозвать доступ"}</button>
      </form>

      <div className="staff-box">
        <h3>Команда · {team.length}</h3>
        {team.map((person) => (
          <div className="staff-row" key={person.actor}>
            <div className="staff-grow">
              <strong>{person.email}</strong>
              <span>
                {roleNames[person.role]}
                {person.actor === actor ? " · Вы" : ""}
              </span>
              <span>{person.actor}</span>
            </div>
            {person.actor !== actor && (
              <button
                className="link"
                onClick={() => {
                  identify(person.email!)
                  choose(person.role)
                }}
              >
                Изменить
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
