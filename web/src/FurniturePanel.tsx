import { useState } from "react"
import {
  Armchair,
  ArrowRightLeft,
  ChevronRight,
  Copy,
  DoorOpen,
  LockKeyhole,
  LockKeyholeOpen,
  Plus,
  Search,
  Settings2,
  SlidersHorizontal,
  Trash2,
} from "lucide-react"
import { FurnitureIcon } from "./FurnitureArt"
import {
  buildItem,
  size,
  templates,
  uuid,
  type Angle,
  type Draft,
  type Item,
  type Kind,
  type Plan,
  type Position,
} from "./types"
import { IconButton, Measure, Modal, Switch } from "./ui"

interface PanelProps {
  draft: Draft
  plan?: Plan
  edit: (next: Draft) => void
  pick: (id: string) => void
  pin: () => void
  search: () => void
  busy: boolean
  dirty: boolean
  viewer: boolean
}
export function FurniturePanel({
  plan,
  draft,
  edit,
  pick,
  pin,
  search,
  busy,
  dirty,
  viewer,
}: PanelProps) {
  const [dialog, setDialog] = useState<"new" | "preferences" | "filters" | null>(null)
  const { furniture, route, preferences, filters } = draft
  const pinned = furniture.items.every((i) => i.fixed)
  const setWidth = (widthMm: number) =>
    edit({ ...draft, route: { ...route, widthMm: Math.max(100, Math.min(5000, widthMm)) } })
  return (
    <section className="settings panel">
      <div className="side-heading">
        <h2>Моя мебель</h2>
        <span className="count">{furniture.items.length}</span>
        {!viewer && (
          <IconButton label="Параметры поиска" onClick={() => setDialog("filters")}>
            <SlidersHorizontal />
          </IconButton>
        )}
      </div>
      <div className="item-list">
        {furniture.items.map((item) => (
          <button key={item.id} className="item-row" onClick={() => pick(item.id)}>
            <FurnitureIcon kind={item.kind} />
            <div>
              <strong>{item.name}</strong>
              <span>
                {size(item.widthMm)} × {size(item.depthMm)} см
              </span>
              {item.frontMm > 0 && (
                <small>
                  + {size(item.frontMm)} см {item.kind === "desk" ? "для стула" : "спереди"}
                </small>
              )}
            </div>
            {item.fixed ? <LockKeyhole className="pinned" size={16} /> : <ChevronRight size={17} />}
          </button>
        ))}
      </div>
      {!viewer && (
        <button
          className="add-item"
          disabled={furniture.items.length >= 24}
          onClick={() => setDialog("new")}
        >
          <Plus size={17} />
          Добавить предмет
        </button>
      )}
      {!viewer && (
        <button className="pin-all" onClick={pin}>
          {pinned ? <LockKeyholeOpen size={16} /> : <LockKeyhole size={16} />}
          {pinned ? "Снять фиксацию" : "Закрепить расстановку"}
        </button>
      )}
      <div className="section-rule" />
      <div className="side-heading constraints">
        <h3>Условия</h3>
        {!viewer && (
          <IconButton label="Настроить пожелания" onClick={() => setDialog("preferences")}>
            <Settings2 />
          </IconButton>
        )}
      </div>
      <div className="width-label">
        <ArrowRightLeft size={17} />
        Ширина прохода
      </div>
      <div className="stepper">
        <IconButton
          label="Уменьшить проход"
          disabled={viewer || route.widthMm <= 100}
          onClick={() => setWidth(route.widthMm - 50)}
        >
          <span>−</span>
        </IconButton>
        <Measure
          label="Минимальный проход"
          readOnly={viewer}
          value={route.widthMm}
          min={100}
          max={5000}
          onChange={setWidth}
        />
        <IconButton
          label="Увеличить проход"
          disabled={viewer || route.widthMm >= 5000}
          onClick={() => setWidth(route.widthMm + 50)}
        >
          <Plus />
        </IconButton>
      </div>
      {plan && plan.doors.length > 2 ? (
        <div className="pair route-pair">
          {(["from", "to"] as const).map((field) => (
            <label key={field}>
              {field === "from" ? "Откуда" : "Куда"}
              <select
                value={route[field]}
                disabled={viewer}
                onChange={(event) =>
                  edit({ ...draft, route: { ...route, [field]: event.target.value } })
                }
              >
                {plan.doors.map((door, index) => (
                  <option
                    key={door.id}
                    value={door.id}
                    disabled={door.id === route[field === "from" ? "to" : "from"]}
                  >
                    {door.id === "entrance"
                      ? "Вход"
                      : door.id === "balcony"
                        ? "Балкон"
                        : "Проём " + (index + 1)}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      ) : (
        <div className="door-label">
          <DoorOpen size={15} />
          <span>
            {route.from === "entrance" ? "Вход" : route.from} →{" "}
            {route.to === "balcony" ? "Балкон" : route.to}
          </span>
        </div>
      )}
      {!viewer && (
        <Switch
          label="Столы ближе к окну"
          checked={preferences.desks_near_window > 0}
          onChange={(v) =>
            edit({ ...draft, preferences: { ...preferences, desks_near_window: v ? 3 : 0 } })
          }
        />
      )}
      {!viewer && draft.planIds.length > 0 && (
        <button className="link" onClick={() => edit({ ...draft, planIds: [] })}>
          Вернуться к каталогу
        </button>
      )}
      {!viewer && (
        <div className="search-action">
          <button className="primary full" disabled={busy || !furniture.items.length} onClick={search}>
            <Search size={19} />
            {busy
              ? "Проверяем…"
              : draft.planIds.length
                ? "Проверить планы"
                : dirty
                  ? "Пересчитать"
                  : "Найти квартиры"}
          </button>
        </div>
      )}
      {dialog === "new" && (
        <Modal title="Добавить предмет" onClose={() => setDialog(null)}>
          <div className="templates">
            {(Object.keys(templates) as Kind[]).map((kind) => (
              <button
                key={kind}
                onClick={() => {
                  const item = buildItem(kind)
                  edit({ ...draft, furniture: { ...furniture, items: [...furniture.items, item] } })
                  pick(item.id)
                  setDialog(null)
                }}
              >
                <FurnitureIcon kind={kind} />
                <span>{templates[kind][0]}</span>
              </button>
            ))}
          </div>
        </Modal>
      )}
      {dialog === "preferences" && (
        <Modal title="Пожелания" onClose={() => setDialog(null)}>
          <p className="sub">
            От 0 до 10. Чем выше число, тем важнее пожелание. Размеры и проход обязательны.
          </p>
          {(["desks_near_window", "separate_desks", "free_center"] as const).map((k) => (
            <label key={k} className="range">
              <span>
                {
                  {
                    desks_near_window: "Столы у окна",
                    separate_desks: "Разделить рабочие места",
                    free_center: "Свободный центр",
                  }[k]
                }
                <b>{preferences[k]}</b>
              </span>
              <input
                type="range"
                min="0"
                max="10"
                value={preferences[k]}
                onChange={(e) =>
                  edit({ ...draft, preferences: { ...preferences, [k]: Number(e.target.value) } })
                }
              />
            </label>
          ))}
          <button className="primary full" onClick={() => setDialog(null)}>
            Готово
          </button>
        </Modal>
      )}
      {dialog === "filters" && (
        <Modal title="Параметры поиска" onClose={() => setDialog(null)}>
          <FiltersForm
            filters={filters}
            onSave={(values) => {
              edit({ ...draft, filters: values, planIds: [] })
              setDialog(null)
            }}
          />
        </Modal>
      )}
    </section>
  )
}

export function FiltersForm({
  filters,
  onSave,
}: {
  filters: Draft["filters"]
  onSave: (next: Draft["filters"]) => void
}) {
  const [values, set] = useState(filters)
  return (
    <form
      className="form"
      onSubmit={(e) => {
        e.preventDefault()
        onSave(values)
      }}
    >
      <label>
        Город
        <input
          placeholder="Все города"
          maxLength={128}
          value={values.city}
          onChange={(e) => set({ ...values, city: e.target.value })}
        />
      </label>
      <label>
        Бюджет до, ₽
        <input
          type="number"
          placeholder="Без ограничения"
          min={1}
          value={values.maxPrice ?? ""}
          onChange={(e) => set({ ...values, maxPrice: Number(e.target.value) || null })}
        />
      </label>
      <label>
        Комнаты
        <select
          value={values.rooms ?? ""}
          onChange={(e) =>
            set({ ...values, rooms: e.target.value === "" ? null : Number(e.target.value) })
          }
        >
          <option value="">Любые</option>
          <option value="0">Студия</option>
          {[1, 2, 3, 4, 5].map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </label>
      <button className="primary">Применить фильтры</button>
      <button
        type="button"
        className="link"
        onClick={() => onSave({ city: "", maxPrice: null, rooms: null })}
      >
        Сбросить
      </button>
    </form>
  )
}

interface DetailProps {
  item: Item
  pos?: Position
  plan?: Plan
  canRemove: boolean
  submit: (value: Item | null, duplicate?: boolean) => void
  close: () => void
  viewer: boolean
}
export function Detail({ item, pos, plan, canRemove, submit, close, viewer }: DetailProps) {
  const [value, setValue] = useState(item)
  const update = (patch: Partial<Item>) => setValue({ ...value, ...patch })
  const setFixed = (value: Position | undefined) => {
    if (!value) update({ fixed: null })
    else update({ fixed: { roomId: value.roomId, x: value.x, y: value.y, angle: value.angle } })
  }
  const pose = value.fixed
  return (
    <Modal title="Параметры предмета" onClose={close}>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault()
          submit(value)
        }}
      >
        <fieldset disabled={viewer}>
          <div className="edit-title">
            <FurnitureIcon kind={value.kind} />
            <label>
              Название
              <input
                required
                maxLength={80}
                value={value.name}
                onChange={(e) => update({ name: e.target.value })}
              />
            </label>
          </div>
          <div className="pair">
            <Measure
              label="Ширина"
              value={value.widthMm}
              min={10}
              onChange={(widthMm) => update({ widthMm })}
            />
            <Measure
              label="Глубина"
              value={value.depthMm}
              min={10}
              onChange={(depthMm) => update({ depthMm })}
            />
            <Measure
              label={value.kind === "desk" ? "Зона стула" : "Свободно спереди"}
              value={value.frontMm}
              onChange={(frontMm) => update({ frontMm })}
            />
            <Measure
              label="Отступ от стен"
              value={value.marginMm}
              onChange={(marginMm) => update({ marginMm })}
            />
          </div>
          <div className="small-title">Разрешённые повороты</div>
          <div className="pills">
            {([0, 90, 180, 270] as Angle[]).map((angle) => (
              <button
                key={angle}
                type="button"
                disabled={
                  pose?.angle === angle ||
                  (value.rotations.length === 1 && value.rotations.includes(angle))
                }
                aria-pressed={value.rotations.includes(angle)}
                onClick={() => {
                  const list = value.rotations
                  update({
                    rotations: list.includes(angle) ? list.filter((a) => a !== angle) : [...list, angle],
                  })
                }}
              >
                {angle}°
              </button>
            ))}
          </div>
          {plan && (
            <label>
              Размещение
              <select
                disabled={!!pose}
                value={value.allowedRooms[0] ?? ""}
                onChange={(e) => update({ allowedRooms: e.target.value ? [e.target.value] : [] })}
              >
                <option value="">Все комнаты</option>
                {plan.rooms.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Switch
            checked={!!pose}
            onChange={(enabled) =>
              setFixed(
                enabled
                  ? pos || {
                      x: 50,
                      y: 50,
                      angle: value.rotations[0],
                      roomId: plan?.rooms[0]?.id || "living",
                    }
                  : undefined,
              )
            }
            label="Закрепить на плане"
          />
          {pose && (
            <div className="triple">
              <Measure label="Координата X" value={pose.x} onChange={(x) => setFixed({ ...pose, x })} />
              <Measure label="Координата Y" value={pose.y} onChange={(y) => setFixed({ ...pose, y })} />
              <label>
                Поворот
                <select
                  value={pose.angle}
                  onChange={(e) => setFixed({ ...pose, angle: Number(e.target.value) as Angle })}
                >
                  {value.rotations.map((angle) => (
                    <option key={angle} value={angle}>
                      {angle}°
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          {pose && (
            <p className="small">
              Точка отсчёта — левый нижний угол плана. Стрелки сдвигают на 1 см, с Shift — на 10 см.
            </p>
          )}
        </fieldset>
        {!viewer && (
          <div className="actions">
            <IconButton
              disabled={!canRemove}
              label="Удалить предмет"
              className="danger"
              onClick={() => submit(null)}
            >
              <Trash2 />
            </IconButton>
            <IconButton
              label="Дублировать"
              onClick={() => submit({ ...value, id: uuid(), fixed: null }, true)}
            >
              <Copy />
            </IconButton>
            <button className="primary grow">
              <Armchair size={17} />
              Применить
            </button>
          </div>
        )}
      </form>
    </Modal>
  )
}
