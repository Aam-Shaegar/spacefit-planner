import { useMemo, useState } from "react"
import { CalendarDays, RefreshCw } from "lucide-react"
import { download } from "./api"

export type Slots = {
  buyerUpdates: boolean
  internal: boolean
  version: number
  timeZone: string
  times: string[]
}

type Appointment = { appointmentAt: string; timeZone: string; unitId: string; id: string }
export function localDate(row: Appointment) {
  return (
    new Intl.DateTimeFormat("ru-RU", {
      timeZone: row.timeZone,
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(row.appointmentAt)) +
    " · " +
    row.timeZone
  )
}

function saveCalendar(row: Appointment) {
  const stamp = (date: Date) => date.toISOString().replace(/[-:]/g, "").split(".")[0] + "Z"
  const start = new Date(row.appointmentAt)
  const finish = new Date(start.valueOf() + 30 * 60000)
  const file = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//SpaceFit//Visits//RU",
    "CALSCALE:GREGORIAN",
    "BEGIN:VEVENT",
    "UID:" + row.id + "@spacefit.local",
    "DTSTAMP:" + stamp(new Date()),
    "DTSTART:" + stamp(start),
    "DTEND:" + stamp(finish),
    "SUMMARY:Просмотр квартиры " + row.unitId,
    "STATUS:CONFIRMED",
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ]
  download(
    new Blob([file.join("\r\n")], { type: "text/calendar;charset=utf-8" }),
    "visit-" + row.unitId + ".ics",
  )
}

export function AddMeeting({ row }: { row: Appointment }) {
  return (
    <button type="button" className="link add-meeting" onClick={() => saveCalendar(row)}>
      <CalendarDays size={16} />
      Добавить в календарь
    </button>
  )
}

export function Calendar({
  slots,
  value,
  change,
  refresh,
  busy,
}: {
  slots: Slots
  value: string
  change: (when: string) => void
  refresh: () => void
  busy: boolean
}) {
  const { timeZone, times } = slots
  const [expanded, expand] = useState(false)
  const days = useMemo(() => {
    const list = new Map<string, string[]>()
    const label = new Intl.DateTimeFormat("ru-RU", {
      timeZone,
      weekday: "short",
      day: "numeric",
      month: "long",
    })
    for (const moment of times) {
      const day = label.format(new Date(moment))
      if (!list.has(day)) list.set(day, [])
      list.get(day)!.push(moment)
    }
    return list
  }, [times, timeZone])
  const current = [...days.keys()].find((day) => days.get(day)!.includes(value)) || ""
  const hour = new Intl.DateTimeFormat("ru-RU", {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
  return (
    <div className="times">
      <div className="time-heading">
        <strong>Свободное время</strong>
        <button type="button" className="link" disabled={busy} onClick={refresh}>
          <RefreshCw size={14} />
          Обновить время
        </button>
      </div>
      {times.length ? (
        <>
          <label>
            День просмотра
            <select
              value={current}
              disabled={busy}
              onChange={(event) => {
                expand(false)
                change(days.get(event.target.value)![0])
              }}
            >
              {[...days.keys()].map((day) => (
                <option key={day} value={day}>
                  {day}
                </option>
              ))}
            </select>
          </label>
          <div role="group" aria-label="Начало встречи" className="time-options" key={current}>
            {days
              .get(current)
              ?.slice(0, expanded ? undefined : 12)
              .map((when) => (
                <button
                  type="button"
                  disabled={busy}
                  aria-pressed={value === when}
                  key={when}
                  onClick={() => change(when)}
                >
                  {hour.format(new Date(when))}
                </button>
              ))}
          </div>
          {!expanded && Number(days.get(current)?.length) > 12 && (
            <button type="button" className="link" onClick={() => expand(true)}>
              Показать все интервалы · {days.get(current)?.length}
            </button>
          )}
          <p className="small">Часовой пояс · {timeZone}. Длительность показа · 30 мин.</p>
        </>
      ) : (
        <p>Пока нет свободного времени. Уточните расписание у менеджера или зайдите позже.</p>
      )}
    </div>
  )
}
