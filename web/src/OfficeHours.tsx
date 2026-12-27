import { useState } from "react"
import { CalendarDays, X, Plus } from "lucide-react"
import type { Booking } from "./catalogTypes"
import { Measure } from "./ui"

const days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
const times = Array.from({ length: 49 }, (_, index) => index * 30)
function time(minute: number) {
  return String(Math.floor(minute / 60)).padStart(2, "0") + ":" + (minute % 60 ? "30" : "00")
}

export function OfficeHours({
  booking,
  change,
  zone,
  active,
  ready,
  crm,
  internal,
}: {
  booking: Booking
  change: (patch: Partial<Booking>) => void
  zone: string
  active: boolean
  ready: boolean
  crm: boolean
  internal: (on: boolean) => void
}) {
  const [day, choose] = useState("")
  const blocked = booking.closedDates
  const allowed = booking.weekdays
  return (
    <section className="staff-box office">
      <h3>
        <CalendarDays size={18} />
        Запись на просмотр
      </h3>
      <label className="check">
        <input
          type="checkbox"
          checked={booking.internal}
          disabled={!ready && !booking.internal}
          onChange={(e) => internal(e.target.checked)}
        />
        Принимать заявки только в кабинете
      </label>
      {booking.internal ? (
        <p>
          Менеджеры увидят заявки в «Продажах». Свяжитесь с покупателем по подтверждённой почте. Передача
          в CRM отключена.
        </p>
      ) : crm ? (
        <p>Заявки появятся в кабинете и будут отправлены в выбранную CRM.</p>
      ) : (
        <p>Запись отключена. Для работы без CRM включите приём в кабинете.</p>
      )}
      {!ready && (
        <p>
          Для приёма в кабинете оператору нужно подключить почту и ключ подтверждения адреса на сервере.
        </p>
      )}
      {active && (
        <>
          <div className="weekday-group" role="group" aria-label="Дни работы">
            {days.map((label, index) => {
              const id = index + 1
              const checked = allowed.includes(id)
              return (
                <button
                  key={label}
                  type="button"
                  aria-pressed={checked}
                  disabled={checked && allowed.length === 1}
                  onClick={() =>
                    change({
                      weekdays: checked ? allowed.filter((d) => d !== id) : [...allowed, id].sort(),
                    })
                  }
                >
                  {label}
                </button>
              )
            })}
          </div>
          <p>
            Показы по 30 минут. Часы работы указаны в зоне {zone || "UTC"}. Изменения действуют для новых
            заявок.
          </p>
          <div className="staff-columns">
            {(["opens", "closes"] as const).map((field) => (
              <label key={field}>
                {field === "opens" ? "Время открытия" : "Время закрытия"}
                <select
                  value={booking[field]}
                  onChange={(e) => change({ [field]: Number(e.target.value) })}
                >
                  {times
                    .filter((n) => (field === "opens" ? n < booking.closes : n > booking.opens))
                    .map((n) => (
                      <option key={n} value={n}>
                        {time(n)}
                      </option>
                    ))}
                </select>
              </label>
            ))}
            <Measure
              label="Запись не позднее чем за"
              unit="мин"
              factor={1}
              min={10}
              max={20160}
              value={booking.noticeMinutes}
              onChange={(v) => change({ noticeMinutes: v })}
            />
            <Measure
              label="Запись вперёд"
              unit="дн."
              factor={1}
              min={1}
              max={60}
              value={booking.daysAhead}
              onChange={(v) => change({ daysAhead: v })}
            />
          </div>
          {booking.noticeMinutes >= booking.daysAhead * 1440 && (
            <p role="alert">Увеличьте число дней или уменьшите минимальный срок до встречи.</p>
          )}
          <div className="closed-dates">
            <label>
              Исключить дату
              <input
                type="date"
                value={day}
                onChange={(e) => {
                  e.stopPropagation()
                  choose(e.target.value)
                }}
              />
            </label>
            <button
              type="button"
              className="secondary"
              disabled={!day || blocked.includes(day) || blocked.length >= 366}
              onClick={() => {
                change({ closedDates: [...blocked, day].sort() })
                choose("")
              }}
            >
              <Plus size={16} />
              Добавить выходной
            </button>
          </div>
          {!!blocked.length && (
            <div className="logo-tools">
              {blocked.map((value) => (
                <button
                  type="button"
                  className="day-tag"
                  key={value}
                  aria-label={"Вернуть дату " + value}
                  onClick={() => change({ closedDates: blocked.filter((d) => d !== value) })}
                >
                  {value.split("-").reverse().join(".")}
                  <X size={14} />
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  )
}
