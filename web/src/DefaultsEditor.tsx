import { Plus, Trash2 } from "lucide-react"
import { templates, type Kind } from "./types"
import type { Defaults, Starter } from "./catalogTypes"
import { FurnitureIcon } from "./FurnitureArt"
import { IconButton, Measure } from "./ui"

function item(kind: Kind): Starter {
  const [name, widthMm, depthMm, frontMm] = templates[kind]
  return { kind, name, widthMm, depthMm, frontMm, marginMm: 50 }
}
export function DefaultsEditor({
  value,
  change,
}: {
  value: Defaults
  change: (value: Defaults) => void
}) {
  const { items } = value
  const add = (kind: Kind) => change({ ...value, items: [...(items || []), item(kind)] })
  return (
    <section className="staff-box">
      <h3>Начало подбора</h3>
      <p>Параметры для новых проектов. Сохранённые наборы мебели останутся у покупателей.</p>
      <div className="pair">
        <label>
          Город по умолчанию
          <input
            value={value.city}
            maxLength={128}
            placeholder="Все города"
            onChange={(e) => change({ ...value, city: e.target.value })}
          />
        </label>
        <Measure
          label="Ширина прохода"
          min={100}
          max={5000}
          value={value.widthMm}
          onChange={(widthMm) => change({ ...value, widthMm })}
        />
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={!!items}
          onChange={(e) => change({ ...value, items: e.target.checked ? [item("sofa")] : null })}
        />
        Свой стартовый набор мебели
      </label>
      {!items && <p>По умолчанию в подборе диван и два рабочих стола.</p>}
      {items?.map((row, index) => {
        const edit = (patch: Partial<Starter>) =>
          change({ ...value, items: items.map((it, i) => (i === index ? { ...it, ...patch } : it)) })
        return (
          <div key={index} className="starter-item">
            <div className="starter-name">
              <FurnitureIcon kind={row.kind} />
              <select
                aria-label={"Тип предмета " + (index + 1)}
                value={row.kind}
                onChange={(e) => edit(item(e.target.value as Kind))}
              >
                {Object.entries(templates).map(([kind, t]) => (
                  <option key={kind} value={kind}>
                    {t[0]}
                  </option>
                ))}
              </select>
              <input
                required
                maxLength={128}
                aria-label={"Название предмета " + (index + 1)}
                value={row.name}
                onChange={(e) => edit({ name: e.target.value })}
              />
              <IconButton
                label={"Убрать " + row.name}
                disabled={items.length === 1}
                onClick={() => change({ ...value, items: items.filter((_, i) => i !== index) })}
              >
                <Trash2 size={16} />
              </IconButton>
            </div>
            <div className="starter-measures">
              {(["widthMm", "depthMm", "frontMm", "marginMm"] as const).map((field) => (
                <Measure
                  key={field}
                  label={
                    {
                      widthMm: "Ширина",
                      depthMm: "Глубина",
                      frontMm: "Перед мебелью",
                      marginMm: "Отступ",
                    }[field]
                  }
                  value={row[field]}
                  min={field === "depthMm" || field === "widthMm" ? 10 : 0}
                  onChange={(v) => edit({ [field]: v })}
                />
              ))}
            </div>
          </div>
        )
      })}
      {items && (
        <div className="starter-actions">
          <button
            type="button"
            className="secondary"
            disabled={items.length >= 24}
            onClick={() => add("desk")}
          >
            <Plus size={16} />
            Добавить предмет
          </button>
          <span>{items.length} из 24</span>
        </div>
      )}
    </section>
  )
}
