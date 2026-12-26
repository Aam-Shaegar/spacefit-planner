import { useEffect, useState } from "react"
import {
  ChevronRight,
  FileImage,
  FilePlus2,
  PencilRuler,
  Plus,
  RotateCw,
  Trash2,
  UploadCloud,
} from "lucide-react"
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

export function AssetPage({
  asset,
  project,
  page,
  thumb = false,
}: {
  asset: Asset
  project: string
  page: number
  thumb?: boolean
}) {
  const [url, setUrl] = useState("")
  const [error, setError] = useState("")
  useEffect(() => {
    let object = ""
    const controller = new AbortController()
    setError("")
    setUrl("")
    api<Blob>(
      "/assets/" + asset.id + "/" + page + "?thumb=" + thumb,
      "GET",
      undefined,
      project,
      undefined,
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return
        object = URL.createObjectURL(data)
        setUrl(object)
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(message(err))
      })
    return () => {
      controller.abort()
      if (object) URL.revokeObjectURL(object)
    }
  }, [asset.id, project, page, thumb])
  if (error) return <span role="alert">{error}</span>
  return url ? <img src={url} alt={"Страница " + (page + 1)} /> : <Busy text="" />
}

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
      windows: next.windows,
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
          <summary>{i === 0 ? "Входная дверь" : i === 1 ? "Дверь балкона" : "Проём " + (i + 1)}</summary>
          <DoorFields door={d} update={replaceDoor} />
          {i >= 2 && (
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
              { id: uuid(), start: [1000, 0], end: [2000, 0], swing: 0, angle: 90 },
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
  workspace: Workspace
  project: string
  close: () => void
  saved: (id: string) => void
  initial?: Plan
}
export function PlanImport({ workspace, project, close, saved, initial }: ImportProps) {
  const [asset, setAsset] = useState<Asset | null>(null)
  const [page, setPage] = useState(0)
  const [rotation, rotate] = useState(0)
  const [editing, setEditing] = useState(!!initial)
  const [expected, setExpected] = useState(initial?.id || null)
  const [plan, change] = useState<Plan>(initial || newRoom())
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
      setPage(0)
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
      const response = await api<Started>(
        "/plans",
        "POST",
        {
          plan: {
            ...plan,
            id: uuid(),
            source: "manual",
            checked: false,
            reviewedBy: null,
            extractor: "manual",
            calibration: null,
          },
          confirmed,
          expected,
        },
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
  return (
    <Modal
      title={editing ? "Размеры и контуры" : "Добавить план"}
      onClose={close}
      wide={!!asset || editing}
    >
      {!asset && !editing ? (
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
      ) : (
        <div className="import-grid">
          <div className="paper">
            {asset && (
              <div className="pages">
                {asset.pages.map((_, i) => (
                  <button key={i} aria-pressed={i === page} onClick={() => setPage(i)}>
                    <AssetPage asset={asset} project={project} page={i} thumb />
                    {i + 1}
                  </button>
                ))}
              </div>
            )}
            {asset && (
              <div className={"asset-preview" + (editing ? " small-preview" : "")}>
                <div style={{ transform: "rotate(" + rotation + "deg)" }}>
                  <AssetPage asset={asset} project={project} page={page} />
                </div>
              </div>
            )}
            {editing && (
              <div className="manual-preview">
                <PlanEditor plan={plan} inline />
              </div>
            )}
            {asset && (
              <button className="secondary" onClick={() => rotate((rotation + 90) % 360)}>
                <RotateCw size={17} />
                Повернуть исходник
              </button>
            )}
          </div>
          {!editing ? (
            <div className="form">
              <h3>Страница {page + 1}</h3>
              <p>
                Проверьте размеры и перенесите контуры с выбранной страницы. Пустая схема не получит
                подтверждения.
              </p>
              <button className="primary" onClick={() => setEditing(true)}>
                <FilePlus2 size={17} />
                Ввести размеры вручную
              </button>
              <button className="link" onClick={() => setAsset(null)}>
                Другой файл
              </button>
            </div>
          ) : (
            <form
              className="form"
              onSubmit={(e) => {
                e.preventDefault()
                void save()
              }}
            >
              <ManualFields
                plan={plan}
                change={(value) => {
                  confirm(false)
                  change(value)
                }}
              />
              <Notice />
              <label className="check">
                <input type="checkbox" checked={confirmed} onChange={(e) => confirm(e.target.checked)} />
                Я проверил размеры, двери и препятствия
              </label>
              <button className="primary" disabled={!confirmed || busy}>
                Сохранить и проверить
              </button>
              {conflict && (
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
          )}
        </div>
      )}
      {busy && <Busy text="Обработка файла" />}
      {error && <p role="alert">{error}</p>}
    </Modal>
  )
}
