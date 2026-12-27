import {
  ArrowRight,
  Check,
  ChevronDown,
  CircleAlert,
  CircleCheck,
  DoorOpen,
  House,
  MapPin,
  RotateCw,
  Ruler,
  SlidersHorizontal,
  TriangleAlert,
} from "lucide-react"
import { useState } from "react"
import { FiltersForm } from "./FurniturePanel"
import { PlanEditor } from "./PlanEditor"
import { Badge, Busy, IconButton, Modal } from "./ui"
import { price, size, type Card, type Draft, type Progress, type Snapshot } from "./types"

const plurals = new Intl.PluralRules("ru-RU")
function unitWord(count: number) {
  const form = plurals.select(count)
  return form === "one" ? "квартира" : form === "few" ? "квартиры" : "квартир"
}

interface ResultsProps {
  progress: Progress | null
  snapshots: Record<string, Snapshot>
  selected?: Snapshot
  filters: Draft["filters"]
  changeFilters: (filters: Draft["filters"]) => void
  choose: (id: string) => void
  compare: (id: string) => void
  details: () => void
  privateMode: boolean
  emptyCatalog: boolean
  busy: boolean
  dirty: boolean
  viewer: boolean
}
export function SearchResults({
  progress,
  snapshots,
  selected,
  filters,
  changeFilters,
  choose,
  compare,
  details,
  privateMode,
  emptyCatalog,
  viewer,
  dirty,
  busy,
}: ResultsProps) {
  const [filtering, setFiltering] = useState(false)
  const [sort, setSort] = useState("suitability")
  const [only, setOnly] = useState(false)
  const score: Record<Card["status"], number> = {
    verified: 0,
    needs_measurement: 1,
    unresolved: 2,
    conflict: 3,
  }
  const key = (card: Card) =>
    sort === "price"
      ? (card.units[0]?.price ?? 0)
      : sort === "width"
        ? -(card.clearanceMm?.lowerBound || 0)
        : score[card.status]
  const results = (progress?.results || [])
    .filter((r) => !only || r.status === "verified")
    .sort((a, b) => key(a) - key(b))
  const filterText = [
    filters.city,
    filters.maxPrice ? "до " + (filters.maxPrice / 1000000).toLocaleString("ru-RU") + " млн ₽" : "",
    filters.rooms === 0 ? "Студия" : filters.rooms ? filters.rooms + " комн." : "",
  ]
    .filter(Boolean)
    .join(" · ")
  return (
    <section className="results panel">
      <div className="side-heading">
        <h2>{privateMode ? "Мои планы" : "Планировки"}</h2>
        <span className="count">{progress?.results.length || 0}</span>
        {!privateMode && !viewer && !emptyCatalog && (
          <IconButton label="Фильтры квартир" onClick={() => setFiltering(true)}>
            <SlidersHorizontal />
          </IconButton>
        )}
      </div>
      {dirty && (
        <p className="small note">Показаны результаты до правок. Пересчитайте после изменений.</p>
      )}
      {privateMode && !viewer && (
        <button className="location" onClick={() => changeFilters(filters)}>
          <House size={16} />К каталогу квартир
          <ArrowRight size={15} />
        </button>
      )}
      {!privateMode && !viewer && !emptyCatalog && (
        <button className="location" onClick={() => setFiltering(true)}>
          <MapPin size={16} />
          <span>{filterText || "Все города · Любой бюджет"}</span>
          <ChevronDown size={15} />
        </button>
      )}
      {!emptyCatalog && (
        <div className="result-tools">
          <select aria-label="Сортировка" value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="suitability">Сначала подходящие</option>
            <option value="width">По ширине прохода</option>
            {!privateMode && <option value="price">Сначала дешевле</option>}
          </select>
          <button
            className="only"
            aria-label="Только подходящие"
            title="Только подходящие"
            aria-pressed={only}
            onClick={() => setOnly(!only)}
          >
            <Check size={16} />
          </button>
        </div>
      )}
      {busy && (
        <div className="progress" aria-live="polite">
          <Busy
            text={
              progress?.total
                ? "Проверяем ещё " + Math.max(0, progress.total - progress.checked)
                : "Ищем планировки"
            }
          />
          {progress?.total ? <progress max={progress.total} value={progress.checked} /> : null}
        </div>
      )}
      {!busy && !results.length && (
        <div className="empty">
          <House />
          <h3>
            {emptyCatalog
              ? "Свободных квартир пока нет"
              : only && progress?.results.length
                ? "Нет подтверждённых вариантов"
                : "Нет вариантов"}
          </h3>
          <p>
            {emptyCatalog
              ? "Когда появятся доступные квартиры, запустите поиск ещё раз."
              : only && progress?.results.length
                ? "Покажите все результаты, чтобы увидеть причины и уточнить размеры."
                : "Попробуйте другие условия поиска."}
          </p>
          {!emptyCatalog && only && !!progress?.results.length ? (
            <button className="link" onClick={() => setOnly(false)}>
              Показать все результаты
            </button>
          ) : (
            !emptyCatalog &&
            !viewer &&
            !privateMode &&
            !!filterText && (
              <button
                className="link"
                onClick={() => {
                  setOnly(false)
                  changeFilters({ city: "", rooms: null, maxPrice: null })
                }}
              >
                Сбросить фильтры
              </button>
            )
          )}
        </div>
      )}
      <div className="cards">
        {results.map((r) => {
          const chosen = selected?.id === r.layoutId
          const snapshot = snapshots[r.layoutId]
          const first = r.units[0]
          const name = first?.rooms ? first.rooms + "-комн." : first ? "Студия" : r.title
          return (
            <article className={"result-card" + (chosen ? " active" : "")} key={r.layoutId}>
              <button className="card-main" onClick={() => choose(r.layoutId)} aria-pressed={chosen}>
                <div className="result-top">
                  <div className="thumb">
                    {snapshot ? (
                      <PlanEditor
                        plan={snapshot.plan}
                        result={snapshot}
                        items={snapshot.furniture.items}
                        positions={snapshot.positions}
                        mini
                      />
                    ) : (
                      <div className="preview-wait" />
                    )}
                  </div>
                  <div className="card-info">
                    <strong>
                      {name} · {r.area.toLocaleString("ru-RU")} м²
                    </strong>
                    <span>{first?.building.split(" · ")[0] || "Частный проект"}</span>
                    {first ? (
                      <b>от {price(first.price)}</b>
                    ) : (
                      <b>{r.clearanceMm ? size(r.clearanceMm.lowerBound) + " см" : "Без расчёта"}</b>
                    )}
                  </div>
                </div>
                <div className="card-bottom">
                  <Badge status={r.status} />
                  {first && (
                    <span>
                      {r.units.length} {unitWord(r.units.length)}
                    </span>
                  )}
                </div>
              </button>
              {chosen ? (
                <button className="card-action" onClick={details}>
                  {first ? "Смотреть квартиры" : "Открыть сведения"}
                  <ArrowRight size={16} />
                </button>
              ) : selected ? (
                <button className="compare-link" onClick={() => compare(r.layoutId)}>
                  Сравнить с выбранной
                </button>
              ) : null}
            </article>
          )
        })}
      </div>
      {filtering && (
        <Modal title="Фильтры квартир" onClose={() => setFiltering(false)}>
          <FiltersForm
            filters={filters}
            onSave={(values) => {
              setFiltering(false)
              changeFilters(values)
            }}
          />
        </Modal>
      )}
    </section>
  )
}

export function ClearanceCard({
  view,
  dirty,
  onRetry,
  onUnpin,
  pinned,
  busy,
}: {
  view: Snapshot
  dirty: boolean
  onRetry: () => void
  onUnpin: () => void
  pinned: boolean
  busy: boolean
}) {
  const status = dirty || view.stale ? "draft" : view.status
  const Icon = {
    draft: RotateCw,
    verified: CircleCheck,
    conflict: CircleAlert,
    needs_measurement: Ruler,
    unresolved: TriangleAlert,
  }[status]
  const title = {
    draft: view.stale ? "Версия устарела" : "Параметры изменены",
    verified: "Проход свободен",
    conflict: "Расстановка не подходит",
    needs_measurement: "Нужен замер",
    unresolved: "Решение не найдено",
  }[status]
  const gap = view.clearanceMm
  return (
    <section className={"clearance " + status} aria-live="polite">
      <div className="verdict">
        <div className="verdict-icon">
          <Icon size={22} />
        </div>
        <div>
          <h3>{title}</h3>
          {status === "verified" ? (
            <p>Минимум {size(view.route.widthMm)} см по всему маршруту</p>
          ) : status === "draft" ? (
            <p>{view.stale ? "Открыт сохранённый план." : "Для подтверждения нужен расчёт."}</p>
          ) : (
            view.violations.map((v, i) => <p key={i}>{v.message}</p>)
          )}
        </div>
      </div>
      {gap && status !== "draft" && (
        <div className="metrics">
          <div>
            <span>По плану</span>
            <strong>
              {size(gap.nominal)} <small>см</small>
            </strong>
          </div>
          <div>
            <span>С допуском</span>
            <strong>
              {size(gap.lowerBound)} <small>см</small>
            </strong>
          </div>
        </div>
      )}
      {status !== "verified" && (
        <div className="retry">
          {pinned && (
            <button className="link" onClick={onUnpin}>
              Снять фиксацию
            </button>
          )}
          <button className="secondary" disabled={busy} onClick={onRetry}>
            {status === "unresolved" ? "Углублённый поиск" : "Пересчитать"}
          </button>
        </div>
      )}
    </section>
  )
}

export function ApartmentList({ view, choose }: { view: Snapshot; choose?: (id: string) => void }) {
  return (
    <div className="form">
      <h3>{view.plan.title}</h3>
      <div className="unit-list">
        {view.units.map((unit) => (
          <div key={unit.id} className="unit">
            <div className="unit-top">
              <DoorOpen />
              <div>
                <strong>
                  Квартира {unit.id} · {unit.floor} этаж
                </strong>
                <p>{unit.building}</p>
              </div>
              <strong>{price(unit.price)}</strong>
            </div>
            {unit.stale && <p>Наличие уточнит менеджер</p>}
            {choose && (
              <button className="primary full" onClick={() => choose(unit.id)}>
                Выбрать квартиру
              </button>
            )}
          </div>
        ))}
      </div>
      {!view.units.length && <p>Источник — личный проект либо архивная версия без доступных квартир.</p>}
      <p>
        Погрешность каждой границы ±{size(view.plan.toleranceMm)} см. Версия {view.plan.id}.
      </p>
    </div>
  )
}
