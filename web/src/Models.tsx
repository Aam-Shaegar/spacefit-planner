import { useEffect, useState } from "react"
import { ShieldCheck, Undo2 } from "lucide-react"
import { api } from "./api"
import { date } from "./types"
import type { StaffAction } from "./Staff"

const phases = {
  primary: "Основная версия",
  shadow: "Сравнение на копиях",
  canary: "Проверка на 5% загрузок",
}
const sources = { pdf: "PDF", scan: "Сканы", photo: "Снимки" }
type Source = keyof typeof sources
type Phase = keyof typeof phases
type Metric = {
  source: Source
  plans: number
  openingF1: number | null
  scaleAccuracy: number | null
  scaled: number
  falseConfirmations: number
  confirmations: number
  upper95: number | null
  recall: number | null
  passed: boolean
}
type Report = {
  digest: string
  version: string
  artifact: string
  protocol: string
  synthetic: boolean
  mine: boolean
  submittedAt: string
  metrics: Metric[]
  accepted: boolean | null
}
type Pair = {
  source: Source
  pairs: number
  pending: number
  failed: number
  changed: number
  lostRooms: number
  slowerByMs: number | null
}
type Change = {
  revision: number
  phase: Phase
  candidate: string
  changedAt: string
  reason: "operator" | "inference" | "quality"
  effects: {
    withdrawn: number
    rechecks: number
    stopped: number
    unpublished: number
    recalculations: number
  }
}
type Status = {
  runtime: {
    baseline: string | null
    candidate: string | null
    artifact: string | null
    development: boolean
  }
  policy: { phase: Phase; revision: number; sources: Source[] }
  qualified: Source[]
  pairs: Pair[]
  events: Change[]
  evaluations: Report[]
}
type Props = { run: StaffAction; reload: () => Promise<void> }
const url = "/admin/models"
const reportUrl = "/admin/evaluations"
const reason = { operator: "Вручную", inference: "Сбой распознавания", quality: "Нарушение порогов" }
const format = (value: number | null) =>
  value === null
    ? "Нет данных"
    : value.toLocaleString("ru-RU", { style: "percent", maximumFractionDigits: 3 })
const complete = (p: Pair) => p.pairs > 0 && !p.pending && !p.failed && !p.lostRooms

export function Models({ run, reload }: Props) {
  const [data, set] = useState<Status>()
  const [selected, select] = useState<Source[]>([])
  const [file, pick] = useState<File>()
  const [accepted, approve] = useState("")
  const [confirm, ask] = useState<Phase>()
  async function load() {
    const report = await api<Status>(url)
    set(report)
    select([])
    ask(undefined)
    approve("")
  }
  useEffect(() => {
    void run(load)
  }, [])
  if (!data) return null
  const { runtime, policy, pairs, qualified, events, evaluations } = data
  function apply(phase: Phase) {
    void run(async () => {
      const outcome = await api<Change>(url, "PUT", {
        expected: policy.revision,
        phase,
        sources: phase === "canary" ? selected : [],
      })
      await load()
      await reload()
      return phase === "primary"
        ? "Основная версия восстановлена. На повторную проверку отправлено " +
            outcome.effects.rechecks +
            "."
        : phase === "shadow"
          ? "Сравнение на копиях началось"
          : "Кандидат получает 5% новых загрузок выбранных типов"
    })
  }
  function review(digest: string, accept: boolean) {
    void run(async () => {
      await api(reportUrl + "/review", "POST", { digest, accept })
      await load()
      await reload()
      return accept
        ? "Независимая проверка подтверждена. Сверьте статус модели и журнал."
        : "Отчёт отклонён"
    })
  }
  return (
    <>
      <div className="staff-row">
        <h3>
          <ShieldCheck size={19} /> {phases[policy.phase]}
        </h3>
        <button className="secondary" onClick={() => void run(load)}>
          Обновить сравнение
        </button>
      </div>
      <div className="staff-columns">
        <section className="staff-box">
          <h3>Распознавание</h3>
          <div className="staff-grow">
            <strong>{runtime.baseline || "Не подключено"}</strong>
            <span>Основная версия</span>
          </div>
          <div className="staff-grow">
            <strong>{runtime.candidate || "Не подключён"}</strong>
            <span>Кандидат {runtime.artifact && "· " + runtime.artifact.slice(0, 12)}</span>
          </div>
          {runtime.development && (
            <p className="note">
              Контур разработки. Проверки на учебных данных не дают допуска к работе с клиентами.
            </p>
          )}
          {policy.phase === "canary" && (
            <p>Источники · {policy.sources.map((s) => sources[s]).join(", ")}</p>
          )}
          <p>
            Пользователь всегда сверяет размеры и проёмы. Новые планы попадают в каталог после ручной
            проверки.
          </p>
          {policy.phase === "primary" ? (
            runtime.baseline && runtime.candidate ? (
              <button className="primary" onClick={() => apply("shadow")}>
                Начать сравнение на копиях
              </button>
            ) : (
              <p>Для сравнения подключите два сервиса с разными версиями весов.</p>
            )
          ) : (
            <button className="secondary" onClick={() => ask("primary")}>
              <Undo2 size={16} />
              Вернуть основную версию
            </button>
          )}
        </section>
        <section className="staff-box">
          <h3>Сравнение ответов</h3>
          {!pairs.length && (
            <p>
              Пар пока нет. В режиме сравнения новая загрузка поступит обеим версиям. Пользователь увидит
              результат основной.
            </p>
          )}
          {pairs.map((p) => {
            const allowed = complete(p) && (runtime.development || qualified.includes(p.source))
            return (
              <div key={p.source} className="staff-grow">
                <strong>
                  {sources[p.source]} · пар {p.pairs}, ошибок {p.failed}, в работе {p.pending}
                </strong>
                <span>
                  Различий {p.changed} · меньше комнат в {p.lostRooms} случаях · разница времени{" "}
                  {p.slowerByMs === null ? "—" : p.slowerByMs + " мс"}
                </span>
                {policy.phase === "shadow" &&
                  (allowed ? (
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={selected.includes(p.source)}
                        onChange={(e) =>
                          select(
                            e.target.checked
                              ? [...selected, p.source]
                              : selected.filter((s) => s !== p.source),
                          )
                        }
                      />
                      Включить {sources[p.source]}
                    </label>
                  ) : (
                    <span>Сначала завершите сравнение и проверьте качество.</span>
                  ))}
              </div>
            )
          })}
          {policy.phase === "shadow" && (
            <button className="primary" disabled={!selected.length} onClick={() => ask("canary")}>
              Перейти к 5% загрузок
            </button>
          )}
        </section>
      </div>
      {confirm && (
        <section className="staff-box" role="group" aria-label="Подтверждение смены версии">
          <strong>
            {confirm === "primary"
              ? "Отозвать результаты кандидата?"
              : "Показать ответы кандидата части пользователей?"}
          </strong>
          <p>
            {confirm === "primary"
              ? "Затронутые типы исчезнут из выдачи. Планы поступят на повторное распознавание без нового списания. Для публикации нужно заново подтвердить размеры."
              : "Из новых загрузок выбранных типов 5% получит кандидат. Контроль размеров остаётся обязательным."}
          </p>
          <div className="staff-row">
            <button className="secondary" onClick={() => ask(undefined)}>
              Отмена
            </button>
            <button
              className="primary"
              disabled={confirm === "canary" && !selected.length}
              onClick={() => apply(confirm)}
            >
              Подтвердить смену
            </button>
          </div>
        </section>
      )}
      <section className="staff-box">
        <h3>Независимые обмеры</h3>
        <p>
          Подтверждены для кандидата по реальным данным ·{" "}
          {qualified.length ? qualified.map((s) => sources[s]).join(", ") : "нет источников"}
        </p>
        <div className="staff-row">
          <label className="staff-grow">
            Протокол измерений JSON
            <input
              type="file"
              accept=".json,application/json"
              onChange={(e) => pick(e.target.files?.[0])}
            />
          </label>
          <button
            className="secondary"
            disabled={!file}
            onClick={() =>
              void run(async () => {
                if (!file || file.size > 8 * 1024 ** 2) throw Error("Укажите файл до 8 МБ")
                let body: unknown
                try {
                  body = JSON.parse(await file.text())
                } catch {
                  throw Error("Проверьте синтаксис JSON")
                }
                await api<Report>(reportUrl, "POST", body)
                await load()
                return "Показатели рассчитаны. Передайте исходный протокол второму проверяющему по закрытому каналу."
              })
            }
          >
            Проверить протокол
          </button>
        </div>
        {evaluations.map((row) => (
          <details key={row.digest}>
            <summary>
              {row.version} · {row.synthetic ? "Синтетика" : "Независимые обмеры"} ·{" "}
              {date(row.submittedAt)} ·{" "}
              {row.accepted === null ? "Ожидает проверки" : row.accepted ? "Принят" : "Отклонён"}
            </summary>
            <div className="staff-grow">
              <span>SHA-256 пакета · {row.digest}</span>
              <span>Веса · {row.artifact}</span>
              <span>Сверка с базовым методом и проверка сборки · {row.protocol}</span>
            </div>
            <div className="staff-table" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    {[
                      "Источник",
                      "Планы",
                      "F1 проёмов",
                      "Масштаб",
                      "Ошибки",
                      "Верхняя граница",
                      "Полнота",
                      "Пороги",
                    ].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {row.metrics.map((m) => (
                    <tr key={m.source}>
                      <td>{sources[m.source]}</td>
                      <td>{m.plans}</td>
                      <td>{format(m.openingF1)}</td>
                      <td>
                        {format(m.scaleAccuracy)} из {m.scaled}
                      </td>
                      <td>
                        {m.falseConfirmations} из {m.confirmations}
                      </td>
                      <td>{format(m.upper95)}</td>
                      <td>{format(m.recall)}</td>
                      <td>{m.passed ? "Выполнены" : "Не выполнены"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {row.accepted === null &&
              (row.mine ? (
                <p>Для подтверждения нужен другой администратор.</p>
              ) : (
                <>
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={accepted === row.digest}
                      onChange={(e) => approve(e.target.checked ? row.digest : "")}
                    />
                    Сверены независимость групп, разрешение на обработку, хеши, обмеры, отказы и
                    сравнение сборок
                  </label>
                  <p>
                    Если подтверждённый протокол не проходит пороги для активной группы, система отзовёт
                    результаты кандидата.
                  </p>
                  <div className="staff-row">
                    <button className="secondary" onClick={() => review(row.digest, false)}>
                      Отклонить протокол
                    </button>
                    <button
                      className="primary"
                      disabled={accepted !== row.digest}
                      onClick={() => review(row.digest, true)}
                    >
                      Подтвердить обмеры
                    </button>
                  </div>
                </>
              ))}
          </details>
        ))}
      </section>
      <h3>История смены версий</h3>
      {!events.length && <p>Смена версий ещё не выполнялась.</p>}
      {events.map((item) => (
        <div key={item.revision} className="staff-row">
          <div className="staff-grow">
            <strong>
              {phases[item.phase]} · {reason[item.reason]}
            </strong>
            <span>
              {date(item.changedAt)} · кандидат {item.candidate} · изменение {item.revision}
            </span>
            {item.phase === "primary" && (
              <span>
                Отозвано ответов {item.effects.withdrawn} · повторных проверок {item.effects.rechecks} ·
                планов остановлено {item.effects.stopped} · скрыто публикаций {item.effects.unpublished}{" "}
                · пересчётов {item.effects.recalculations}
              </span>
            )}
          </div>
        </div>
      ))}
    </>
  )
}
