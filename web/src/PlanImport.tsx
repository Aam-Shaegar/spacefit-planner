import { useState } from "react"
import { ChevronRight, FileImage, PencilRuler, Plus, Trash2, UploadCloud } from "lucide-react"
import { api, message, RequestError } from "./api"
import { PlanEditor } from "./PlanEditor"
import { Busy, IconButton, Measure, Modal, Notice } from "./ui"
import {
  newRoom,
  rectangle,
  uuid,
  type Asset,
  type Door,
  type Obstacle,
  type Plan,
  type Point,
  type Started,
  type Workspace,
} from "./types"

import { Recovery, Scan } from "./Scan"
import { useImage, type Underlay, type PageRef } from "./Source"

export function DoorFields({ door, update }: { door: Door; update: (d: Door) => void }) {
  return (
    <div className="door-form">
      <div className="pair">
        {(["start", "end"] as const).flatMap((end) =>
          ([0, 1] as const).map((axis) => (
            <Measure
              key={end + axis}
              label={(end === "start" ? "Петля" : "Конец") + (axis ? " Y" : " X")}
              value={door[end][axis]}
              onChange={(v) => {
                const next: Point = [...door[end]]
                next[axis] = v
                update({ ...door, [end]: next })
              }}
            />
          )),
        )}
      </div>
      <label>
        Направление
        <select
          value={door.swing}
          onChange={(e) => update({ ...door, swing: Number(e.target.value) as Door["swing"] })}
        >
          <option value="0">Свободный проём</option>
          <option value="-1">По часовой стрелке</option>
          <option value="1">Против часовой стрелки</option>
        </select>
      </label>
      {door.swing !== 0 && (
        <Measure
          label="Угол открывания"
          value={door.angle}
          min={1}
          max={180}
          unit="°"
          factor={1}
          onChange={(angle) => update({ ...door, angle })}
        />
      )}
    </div>
  )
}

function Vertices({ points, change }: { points: Point[]; change: (points: Point[]) => void }) {
  const [text, set] = useState(
    points
      .slice(0, -1)
      .map(([x, y]) => x / 10 + " " + y / 10)
      .join("\n"),
  )
  const [error, show] = useState(false)
  return (
    <>
      <label>
        Вершины X Y в см, по одной на строку
        <textarea rows={5} value={text} onChange={(e) => set(e.target.value)} />
      </label>
      <button
        type="button"
        className="secondary"
        onClick={() => {
          const parsed = text
            .trim()
            .split("\n")
            .map((line) =>
              line
                .trim()
                .split(/\s+/)
                .map((v) => Math.round(Number(v.replace(",", ".")) * 10)),
            )
          if (
            parsed.length < 3 ||
            parsed.some(
              (p) => p.length !== 2 || p.some((x) => !Number.isFinite(x) || x < 0 || x > 100000),
            )
          ) {
            show(true)
            return
          }
          show(false)
          change([...parsed, parsed[0]] as Point[])
        }}
      >
        Обновить контур
      </button>
      {error && <p role="alert">Укажите хотя бы три разные точки.</p>}
    </>
  )
}

export function ManualFields({ plan, change }: { plan: Plan; change: (value: Plan) => void }) {
  const points = plan.rooms[0]?.outline || []
  const width = Math.max(...points.map((p) => p[0]))
  const height = Math.max(...points.map((p) => p[1]))
  const resize = (w: number, h: number) => {
    const next = newRoom(w, h)
    change({
      ...plan,
      rooms: next.rooms,
      doors: plan.doors.map((d) => {
        const move = ([x, y]: Point): Point => [x === width ? w : x, y === height ? h : y]
        return { ...d, start: move(d.start), end: move(d.end) }
      }),
      windows: plan.windows.map((win) => {
        const move = ([x, y]: Point): Point => [x === width ? w : x, y === height ? h : y]
        return { ...win, start: move(win.start), end: move(win.end) }
      }),
    })
  }
  const replaceDoor = (door: Door) =>
    change({ ...plan, doors: plan.doors.map((d) => (d.id === door.id ? door : d)) })
  return (
    <div className="form">
      <label>
        Название плана
        <input
          required
          value={plan.title}
          maxLength={70}
          onChange={(e) => change({ ...plan, title: e.target.value })}
        />
      </label>
      {plan.rooms.length === 1 && points.length === 5 && (
        <div className="pair">
          <Measure label="Ширина комнаты" value={width} min={500} onChange={(n) => resize(n, height)} />
          <Measure label="Длина комнаты" value={height} min={500} onChange={(n) => resize(width, n)} />
        </div>
      )}
      <Measure
        label="Допуск каждой границы"
        value={plan.toleranceMm}
        max={5000}
        onChange={(v) => change({ ...plan, toleranceMm: v })}
      />
      <details>
        <summary>Стены и комнаты</summary>
        {plan.rooms.map((room) => (
          <div key={room.id} className="inset">
            <div className="line">
              <strong>{room.name}</strong>
              {plan.rooms.length > 1 && (
                <IconButton
                  label="Удалить комнату"
                  onClick={() => change({ ...plan, rooms: plan.rooms.filter((r) => r.id !== room.id) })}
                >
                  <Trash2 />
                </IconButton>
              )}
            </div>
            <Vertices
              key={JSON.stringify(room.outline)}
              points={room.outline}
              change={(outline) =>
                change({
                  ...plan,
                  rooms: plan.rooms.map((r) => (r.id === room.id ? { ...r, outline } : r)),
                })
              }
            />
          </div>
        ))}
        <button
          type="button"
          className="link"
          onClick={() =>
            change({
              ...plan,
              rooms: [
                ...plan.rooms,
                {
                  id: uuid(),
                  name: "Комната " + (plan.rooms.length + 1),
                  outline: rectangle(width, 0, 3000, 3000),
                },
              ],
            })
          }
        >
          <Plus />
          Добавить комнату
        </button>
      </details>
      {plan.doors.map((d, i) => (
        <details key={d.id}>
          <summary>
            {d.id === "entrance"
              ? "Входная дверь"
              : d.id === "balcony"
                ? "Дверь балкона"
                : "Проём " + (i + 1)}
          </summary>
          <DoorFields door={d} update={replaceDoor} />
          {(i >= 2 || (d.id !== "entrance" && d.id !== "balcony")) && (
            <button
              type="button"
              className="link danger"
              onClick={() => change({ ...plan, doors: plan.doors.filter((door) => door.id !== d.id) })}
            >
              Удалить
            </button>
          )}
        </details>
      ))}
      <button
        className="link"
        type="button"
        onClick={() =>
          change({
            ...plan,
            doors: [
              ...plan.doors,
              {
                id: !plan.doors.some((d) => d.id === "entrance")
                  ? "entrance"
                  : !plan.doors.some((d) => d.id === "balcony")
                    ? "balcony"
                    : uuid(),
                start: [1000, 0],
                end: [2000, 0],
                swing: 0,
                angle: 90,
              },
            ],
          })
        }
      >
        <Plus />
        Проём
      </button>
      <details>
        <summary>Окна</summary>
        {plan.windows.map((win, index) => (
          <div className="inset" key={win.id}>
            <div className="line">
              Окно {index + 1}
              <IconButton
                label="Удалить окно"
                onClick={() => change({ ...plan, windows: plan.windows.filter((w) => w.id !== win.id) })}
              >
                <Trash2 />
              </IconButton>
            </div>
            <div className="pair">
              {(["start", "end"] as const).flatMap((k) =>
                ([0, 1] as const).map((axis) => (
                  <Measure
                    label={(k === "start" ? "Начало" : "Конец") + (axis ? " Y" : " X")}
                    key={k + axis}
                    value={win[k][axis]}
                    onChange={(v) => {
                      const pt: Point = [...win[k]]
                      pt[axis] = v
                      change({
                        ...plan,
                        windows: plan.windows.map((w) => (w.id === win.id ? { ...w, [k]: pt } : w)),
                      })
                    }}
                  />
                )),
              )}
            </div>
          </div>
        ))}
        <button
          className="link"
          type="button"
          onClick={() =>
            change({
              ...plan,
              windows: [...plan.windows, { id: uuid(), start: [200, 0], end: [1000, 0] }],
            })
          }
        >
          <Plus />
          Окно
        </button>
      </details>
      {plan.obstacles.map((obs, i) => (
        <details key={obs.id} open>
          <summary>Препятствие {i + 1}</summary>
          <div className="inset">
            <select
              aria-label="Тип препятствия"
              value={obs.kind}
              onChange={(e) =>
                change({
                  ...plan,
                  obstacles: plan.obstacles.map((o) =>
                    o.id === obs.id ? { ...o, kind: e.target.value as Obstacle["kind"] } : o,
                  ),
                })
              }
            >
              <option value="column">Колонна</option>
              <option value="radiator">Радиатор</option>
              <option value="cabinet">Встроенный шкаф</option>
              <option value="forbidden">Запретная зона</option>
            </select>
            <Vertices
              points={obs.outline}
              change={(outline) =>
                change({
                  ...plan,
                  obstacles: plan.obstacles.map((o) => (o.id === obs.id ? { ...o, outline } : o)),
                })
              }
            />
            <button
              type="button"
              className="link danger"
              onClick={() =>
                change({ ...plan, obstacles: plan.obstacles.filter((o) => o.id !== obs.id) })
              }
            >
              Удалить
            </button>
          </div>
        </details>
      ))}
      <button
        className="link"
        type="button"
        onClick={() =>
          change({
            ...plan,
            obstacles: [
              ...plan.obstacles,
              { id: uuid(), kind: "column", outline: rectangle(250, 250, 450, 450) },
            ],
          })
        }
      >
        <Plus />
        Препятствие
      </button>
    </div>
  )
}

export type ImportProps = {
  recognition: boolean
  workspace: Pick<Workspace, "assets">
  catalog?: { typeId: string; currentId: string; title: string }
  project: string
  close: () => void
  saved: (id: string) => void
  initial?: Plan
  metadata?: Underlay
  manualStart?: boolean
  owner: boolean
  signedIn: boolean
}
export function PlanImport({
  recognition,
  manualStart,
  workspace,
  catalog,
  project,
  close,
  saved,
  initial,
  metadata,
  owner,
  signedIn,
}: ImportProps) {
  const [asset, setAsset] = useState<Asset | null>(null)
  const [editing, setEditing] = useState(!!initial || !!manualStart)
  const [recover, finish] = useState(!!initial && !!metadata?.withdrawn)
  const [reference, setReference] = useState<PageRef>()
  const [evidence, attach] = useState<Underlay | undefined>(initial ? metadata : undefined)
  const [training, allow] = useState(false)
  const [withdrawn, withdraw] = useState(false)
  const input = useImage(project, evidence?.request || reference)
  const [expected, setExpected] = useState(catalog?.currentId || initial?.id || null)
  const [plan, change] = useState<Plan>(
    () =>
      initial || { ...newRoom(), ...(catalog ? { typeId: catalog.typeId, title: catalog.title } : {}) },
  )
  const [confirmed, confirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [conflict, setConflict] = useState(false)
  const upload = async (file: File) => {
    setBusy(true)
    setError("")
    try {
      if (file.size > 20 * 1024 * 1024) throw new Error("Выберите файл до 20 МБ")
      const data = await api<Asset>("/assets", "POST", file, project)
      setAsset(data)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  const save = async () => {
    setBusy(true)
    setError("")
    try {
      const revision = {
        ...plan,
        typeId: catalog?.typeId || plan.typeId,
        id: uuid(),
        checked: false,
        reviewedBy: null,
      }
      const body = evidence
        ? {
            plan: revision,
            confirmed,
            expected,
            predictionId: evidence.predictionId,
            measures: evidence.measures,
            allowTraining: training,
          }
        : {
            plan: { ...revision, source: "manual", extractor: "manual", calibration: null },
            confirmed,
            expected,
          }
      const response = await api<Started>(
        evidence ? "/reviews" : catalog ? "/admin/plans" : "/plans",
        "POST",
        body,
        project,
      )
      saved(response.id)
    } catch (error) {
      setError(message(error))
      setConflict(error instanceof RequestError && error.status === 409)
    } finally {
      setBusy(false)
    }
  }
  async function revoke() {
    if (!initial) return
    try {
      await api("/plans/" + initial.id + "/training", "DELETE", undefined, project)
      withdraw(true)
      allow(false)
    } catch (e) {
      setError(message(e))
    }
  }
  return (
    <Modal
      title={(editing ? "Размеры и контуры" : "Добавить план") + (catalog ? " · " + catalog.typeId : "")}
      onClose={close}
      wide={!!asset || editing}
    >
      {recover && metadata && initial ? (
        <Recovery
          project={project}
          metadata={metadata}
          manual={(request) => {
            attach(undefined)
            change({ ...newRoom(), title: initial.title, typeId: initial.typeId })
            setReference(request)
            finish(false)
          }}
          edit={(draft, detection) => {
            change({ ...draft, title: initial.title, typeId: initial.typeId })
            attach(detection)
            finish(false)
          }}
        />
      ) : !asset && !editing ? (
        <div className="form">
          <label
            className="drop"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault()
              if (e.dataTransfer.files[0]) void upload(e.dataTransfer.files[0])
            }}
          >
            <UploadCloud size={35} />
            <strong>Выберите или перетащите план</strong>
            <span>PDF, PNG, JPEG · до 20 МБ и 80 страниц</span>
            <input
              type="file"
              accept=".png,.jpg,.jpeg,.pdf"
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) void upload(file)
              }}
            />
          </label>
          {!recognition && (
            <p className="sub">
              Чертёж откроется для ручного обмера. Размеры также можно ввести без файла.
            </p>
          )}
          <button className="secondary" onClick={() => setEditing(true)}>
            <PencilRuler size={18} />
            Ввести размеры вручную
          </button>
          {workspace.assets.map((a, i) => (
            <button className="line" key={a.id} onClick={() => setAsset(a)}>
              <FileImage size={20} />
              Чертёж {workspace.assets.length - i} · {a.pages.length} стр.
              <ChevronRight />
            </button>
          ))}
        </div>
      ) : !editing && asset ? (
        <Scan
          recognition={recognition}
          project={project}
          asset={asset}
          back={() => setAsset(null)}
          manual={(request) => {
            setReference(request)
            setEditing(true)
          }}
          edit={(draft, detection) => {
            change(draft)
            attach(detection)
            setEditing(true)
          }}
        />
      ) : (
        <div className="import-grid">
          <div className="paper">
            {reference && input.url && (
              <div className="asset-preview small-preview">
                <img src={input.url} alt="Исходник для обмера" />
              </div>
            )}
            {input.error && <p role="alert">{input.error}</p>}
            <div className="manual-preview">
              <PlanEditor
                plan={plan}
                inline
                source={evidence && input.url ? { ...evidence, url: input.url } : undefined}
              />
            </div>
            {evidence && (
              <p className="small note">
                Сверьте с исходником каждую стену, вход, балкон и окно. Для дверей с полотном укажите
                петлю и направление. Проверьте общие границы соседних комнат.
              </p>
            )}
            {asset && !initial && (
              <button
                className="link"
                onClick={() => {
                  attach(undefined)
                  setReference(undefined)
                  setEditing(false)
                  change({
                    ...newRoom(),
                    ...(catalog ? { typeId: catalog.typeId, title: catalog.title } : {}),
                  })
                  confirm(false)
                  allow(false)
                }}
              >
                Вернуться к исходнику
              </button>
            )}
          </div>
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault()
              void save()
            }}
          >
            {reference && !evidence && (
              <p className="manual-tip">
                <strong>Размеры в полях взяты из примера.</strong> Перенесите с чертежа длины стен,
                положение дверей и окон. Исходник служит для сверки.
              </p>
            )}
            <ManualFields
              plan={plan}
              change={(value) => {
                confirm(false)
                change(value)
              }}
            />
            {evidence && signedIn && owner && (
              <>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={training}
                    onChange={(event) => allow(event.target.checked)}
                  />
                  Разрешаю передачу этой версии и рисунка специалистам разметки для обучения моделей.
                  {catalog ? "Права на публикацию проверяются отдельно." : "Публикация запрещена."}
                </label>
                {initial && evidence.trainingAllowed && !withdrawn && (
                  <button type="button" className="link danger" onClick={revoke}>
                    Отозвать согласие для текущей версии
                  </button>
                )}
                {withdrawn && <p role="status">Согласие отозвано</p>}
              </>
            )}
            <Notice />
            <label className="check">
              <input type="checkbox" checked={confirmed} onChange={(e) => confirm(e.target.checked)} />Я
              проверил размеры, двери и препятствия
            </label>
            <button className="primary" disabled={!confirmed || busy}>
              {catalog ? "Сохранить версию" : "Сохранить и проверить"}
            </button>
            {conflict && !catalog && (
              <button
                type="button"
                className="link"
                onClick={() => {
                  change({ ...plan, typeId: uuid() })
                  setExpected(null)
                  setConflict(false)
                  setError("")
                }}
              >
                Создать копию
              </button>
            )}
          </form>
        </div>
      )}
      {busy && <Busy text="Обработка файла" />}
      {error && <p role="alert">{error}</p>}
    </Modal>
  )
}
