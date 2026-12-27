import { useState } from "react"
import { api } from "./api"
import type { Change } from "./catalogTypes"
import { date } from "./types"

const url = "/admin/handoffs"
const state = {
  ready: "Действует",
  revoked: "Отозвано",
  expired: "Срок истёк",
  complete: "Исполнено",
  resumed: "Доступ возобновлён",
}
type Action = "export" | "suspend"
type Ticket = {
  id: string
  kind: Action
  revision: string
  state: keyof typeof state
  createdAt: string
  expiresAt: string
  recipientDigest: string | null
  archiveDigest: string | null
}
type Board = {
  revision: string
  activity: { running: number; deliveries: number; meetings: number; orders: number }
  requests: Ticket[]
}

export function Handoffs({ apply }: { apply: Change }) {
  const [data, store] = useState<Board>()
  const [kind, select] = useState<Action>("export")
  const [hash, edit] = useState("")
  const [agreed, approve] = useState(false)
  const [id, identify] = useState(() => crypto.randomUUID())
  const load = async () => {
    const next = await api<Board>(url)
    if (next.revision !== data?.revision || next.requests.some((item) => item.id === id)) {
      approve(false)
      identify(crypto.randomUUID())
    }
    store(next)
  }
  const refresh = () =>
    apply(async () => {
      await load()
      return "Разрешения и состояние очереди обновлены"
    })
  const waiting = data && Object.values(data.activity).some((n) => n > 0)
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open) refresh()
      }}
    >
      <summary>Передача каталога и приостановка доступа</summary>
      <section className="staff-box" aria-label="Обслуживание организации">
        <div className="staff-pair">
          <h3>Разрешения для оператора</h3>
          <button type="button" className="secondary" onClick={refresh}>
            Обновить разрешения
          </button>
        </div>
        {data && (
          <>
            <p>
              Каталог {data.revision}. Разрешение действует 15 минут. Передайте его номер оператору по
              согласованному каналу. Само согласование ничего не выгружает и не отключает.
            </p>
            <div className="staff-stats">
              <div>
                <b>{data.activity.running}</b>В работе
              </div>
              <div>
                <b>{data.activity.deliveries}</b>Ожидают отправки
              </div>
              <div>
                <b>{data.activity.meetings}</b>Открытые встречи
              </div>
              <div>
                <b>{data.activity.orders}</b>Заказы в ожидании
              </div>
            </div>
            <form
              className="form"
              onSubmit={(event) => {
                event.preventDefault()
                apply(async () => {
                  const result = await api<Ticket>(url, "POST", {
                    id,
                    kind,
                    revision: data.revision,
                    recipientDigest: kind === "export" ? hash : null,
                  })
                  edit("")
                  approve(false)
                  await load()
                  return result.state === "ready"
                    ? "Разрешение создано. Передайте номер оператору."
                    : state[result.state]
                })
              }}
            >
              <label>
                Операция
                <select
                  value={kind}
                  onChange={(e) => {
                    select(e.target.value as Action)
                    approve(false)
                    identify(crypto.randomUUID())
                  }}
                >
                  <option value="export">Выгрузить каталог</option>
                  <option value="suspend">Приостановить доступ</option>
                </select>
              </label>
              {kind === "export" ? (
                <>
                  <p>
                    В зашифрованный файл войдут геометрия, остатки, публикации и месячные расчёты.
                    Частные проекты и контакты не передаются.
                  </p>
                  <label>
                    SHA-256 файла с открытым адресом age
                    <input
                      required
                      value={hash}
                      pattern="[a-f0-9]{64}"
                      maxLength={64}
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => {
                        edit(e.target.value.trim().toLowerCase())
                        approve(false)
                        identify(crypto.randomUUID())
                      }}
                    />
                  </label>
                  <p>Сверьте 64 символа с получателем. Закрытый ключ остаётся у него.</p>
                </>
              ) : (
                <>
                  <p>
                    Оператор закроет все сеансы, отзовёт ссылки и приглашения, остановит набор
                    участников. После возобновления потребуется новый вход. Сроки удаления файлов
                    сохранятся.
                  </p>
                  {waiting && (
                    <p role="alert">Сначала завершите задачи и сверьте заявки, встречи и заказы.</p>
                  )}
                </>
              )}
              <label className="check">
                <input
                  type="checkbox"
                  required
                  checked={agreed}
                  onChange={(e) => approve(e.target.checked)}
                />
                {kind === "export"
                  ? "Я сверил получателя и состав выгрузки"
                  : "Я согласовал приостановку доступа всей организации"}
              </label>
              <button
                type="submit"
                className="primary"
                disabled={!agreed || (kind === "export" ? !/^[a-f0-9]{64}$/.test(hash) : waiting)}
              >
                Выдать разрешение
              </button>
            </form>
            <h3>Последние разрешения</h3>
            {data.requests.length === 0 && <p>Разрешений пока нет</p>}
            <div aria-live="polite">
              {data.requests.map((item) => (
                <div className="staff-row" key={item.id}>
                  <div className="staff-grow">
                    <strong>
                      {item.kind === "export" ? "Выгрузка" : "Приостановка"} · {state[item.state]}
                    </strong>
                    <span>
                      № {item.id} · {item.revision}
                    </span>
                    <span>
                      Выдано {date(item.createdAt)}
                      {item.state === "ready" && " · До " + date(item.expiresAt)}
                    </span>
                    {item.recipientDigest && <span>Получатель · {item.recipientDigest}</span>}
                    {item.archiveDigest && <span>Архив · {item.archiveDigest}</span>}
                  </div>
                  {item.state === "ready" && (
                    <button
                      className="secondary"
                      onClick={() =>
                        apply(async () => {
                          await api(url + "/" + item.id, "DELETE")
                          await load()
                          return "Разрешение отозвано"
                        })
                      }
                    >
                      Отозвать разрешение
                    </button>
                  )}
                </div>
              ))}
            </div>
          </>
        )}
      </section>
    </details>
  )
}
