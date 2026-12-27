import { useState } from "react"
import { api } from "./api"
import { roleNames, type Role, type Board, type Change, type Org } from "./catalogTypes"
import { Handoffs } from "./Handoffs"
import { Measure } from "./ui"

export function Provisioning({
  profile,
  team,
  actor,
  apply,
}: {
  profile: Org
  team: Board["team"]
  actor: string
  apply: Change
}) {
  const [org, edit] = useState(profile)
  const [sites, setSites] = useState(profile.domains.join("\n"))
  const [email, identify] = useState("")
  const [role, choose] = useState<Role | "">("editor")
  return (
    <>
      <div className="staff-columns">
        <form
          className="staff-box"
          onSubmit={(e) => {
            e.preventDefault()
            apply(async () => {
              const domains = sites.split(/\s+/).filter(Boolean)
              await api("/admin/organization", "PUT", { ...org, domains })
              return "Настройки организации сохранены"
            })
          }}
        >
          <h3>Оформление виджета</h3>
          <div className="staff-pair">
            <label>
              Название
              <input
                required
                maxLength={128}
                value={org.name}
                onChange={(e) => edit({ ...org, name: e.target.value })}
              />
            </label>
            <label>
              Цвет
              <input
                type="color"
                value={org.theme.primary}
                onChange={(e) => edit({ ...org, theme: { primary: e.target.value } })}
              />
            </label>
          </div>
          <label>
            Разрешённые сайты
            <textarea
              rows={3}
              value={sites}
              placeholder="https://partner.example.com"
              onChange={(e) => setSites(e.target.value)}
            />
          </label>
          <p>Каждый адрес с HTTPS на отдельной строке, без пути и завершающего слеша.</p>
          <h3>Тариф для застройщика</h3>
          <label>
            Название тарифа
            <input
              required
              value={org.tariff.name}
              onChange={(e) => edit({ ...org, tariff: { ...org.tariff, name: e.target.value } })}
            />
          </label>
          <div className="pair">
            {(["onboarding", "complexMonth", "planLimit"] as const).map((field) => (
              <Measure
                key={field}
                label={
                  {
                    onboarding: "Подключение",
                    complexMonth: "За ЖК в месяц",
                    planLimit: "Планов в месяц",
                  }[field]
                }
                unit={field === "planLimit" ? "шт." : "₽"}
                max={field === "planLimit" ? 1000000 : 1e10}
                factor={field === "planLimit" ? 1 : 100}
                value={org.tariff[field]}
                onChange={(value) => edit({ ...org, tariff: { ...org.tariff, [field]: value } })}
              />
            ))}
          </div>
          <h3>Профили интеграций</h3>
          <p>Укажите имена подключений на сервере. Секреты и URL сюда не вводятся.</p>
          <div className="pair">
            {(["crm", "payment"] as const).map((field) => (
              <label key={field}>
                {field === "crm" ? "CRM" : "Оплата"}
                <input
                  placeholder="Не подключено"
                  pattern="[a-zA-Z0-9_\-]{1,80}"
                  value={org.channels[field] || ""}
                  onChange={(e) =>
                    edit({ ...org, channels: { ...org.channels, [field]: e.target.value || null } })
                  }
                />
              </label>
            ))}
          </div>
          <button className="primary">Сохранить настройки</button>
        </form>
        <div className="form">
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
      <Handoffs apply={apply} />
    </>
  )
}
