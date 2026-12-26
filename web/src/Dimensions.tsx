import type { ReactNode, MouseEventHandler } from "react"
import type { Point } from "./types"

export type PixelLine = {
  id: string
  start: Point
  end: Point
  confidence: number
  kind?: "wall" | "dimension" | "door" | "window" | "unknown"
}
type Unit = "mm" | "cm" | "m"
type Label = {
  id: string
  text: string
  center: Point
  lineIds: string[]
  confidence: number
  unit: Unit | null
}
export type Extraction = {
  widthPx: number
  heightPx: number
  lines: PixelLine[]
  openings: PixelLine[]
  labels: Label[]
  rooms: Point[][]
  version: string
  method: string
  warnings: string[]
}
export type Binding = { lineId?: string; unit?: Unit; ignored?: boolean }
export type Choices = Record<string, Binding>
export function dimensionsReviewed(result: Extraction, choices: Choices) {
  return result.labels.every((label) => {
    const binding = choices[label.id]
    return (
      binding?.ignored ||
      !!(
        binding?.lineId &&
        binding.unit &&
        label.lineIds.includes(binding.lineId) &&
        result.lines.some((line) => line.id === binding.lineId)
      )
    )
  })
}

export function LineOverlay({
  result,
  choices,
  source,
  children,
  pick,
}: {
  result: Extraction
  choices: Choices
  source?: string
  children?: ReactNode
  pick?: MouseEventHandler<SVGSVGElement>
}) {
  const { widthPx: w, heightPx: h, lines, openings, labels } = result
  const s = Math.max(w, h) / 600
  const candidates = new Set(
    labels.flatMap((label) => (choices[label.id]?.ignored ? [] : label.lineIds)),
  )
  const selected = new Set(
    Object.values(choices)
      .filter((binding) => !binding.ignored)
      .map((binding) => binding.lineId),
  )
  return (
    <svg
      className="line-overlay"
      viewBox={"0 0 " + w + " " + h}
      aria-label="Исходный план и найденные линии"
      onClick={pick}
    >
      {source && <image href={source} width={w} height={h} preserveAspectRatio="none" />}
      {children}
      {result.rooms.map((room, index) => (
        <polygon
          key={index}
          points={room.map((p) => p.join(",")).join(" ")}
          fill="#7345ed15"
          stroke="#6747db"
          strokeWidth={2 * s}
        />
      ))}
      {[...lines, ...openings].map((line) => {
        const active = selected.has(line.id)
        const candidate = candidates.has(line.id)
        const opening = openings.includes(line)
        const cx = 0.74 * line.start[0] + 0.26 * line.end[0],
          cy = 0.74 * line.start[1] + 0.26 * line.end[1]
        return (
          <g key={line.id}>
            <line
              data-candidate={candidate || undefined}
              x1={line.start[0]}
              y1={line.start[1]}
              x2={line.end[0]}
              y2={line.end[1]}
              stroke={active ? "#06785a" : candidate ? "#cc5d09" : opening ? "#027da3" : "#6048cf"}
              strokeWidth={s * (active || candidate || opening ? 4 : 2)}
              strokeDasharray={candidate && !active ? 8 * s + " " + 4 * s : undefined}
            />
            {candidate && (
              <g transform={"translate(" + cx + " " + cy + ") scale(" + s + ")"}>
                <circle r={15} stroke="white" strokeWidth={2} fill={active ? "#06785a" : "#ad5006"} />
                <text textAnchor="middle" y={5} fill="white" fontSize={14}>
                  {lines.indexOf(line) + 1}
                </text>
              </g>
            )}
          </g>
        )
      })}
      {labels.map((label) => (
        <g
          key={label.id}
          transform={
            "translate(" +
            [
              Math.max(33 * s, Math.min(w - 33 * s, label.center[0])),
              Math.max(40 * s, label.center[1]),
            ].join(" ") +
            ") scale(" +
            s +
            ")"
          }
        >
          <text
            textAnchor="middle"
            y={-19}
            paintOrder="stroke"
            stroke="#fff"
            strokeWidth={5}
            fill="#222346"
            fontSize={17}
            fontWeight={650}
          >
            {label.text}
          </text>
        </g>
      ))}
    </svg>
  )
}

export function ConfirmDimensions({
  result,
  choices,
  update,
}: {
  result: Extraction
  choices: Choices
  update: (value: Choices) => void
}) {
  return (
    <>
      {result.labels.map((label) => {
        const value = choices[label.id] || {}
        const change = (patch: Binding) => update({ ...choices, [label.id]: { ...value, ...patch } })
        const units = { m: "м", cm: "см", mm: "мм" }
        return (
          <section className="inset" key={label.id}>
            <strong>Подпись «{label.text}»</strong>
            <span className="small">
              {label.unit ? "Вероятная единица — " + units[label.unit] + ". " : ""}Уверенность{" "}
              {(label.confidence * 100).toLocaleString("ru-RU", { maximumFractionDigits: 1 })}%
            </span>
            {!value.ignored && label.lineIds.length > 0 && (
              <>
                <label>
                  Отрезок
                  <select
                    value={value.lineId || ""}
                    onChange={(event) => change({ lineId: event.target.value })}
                  >
                    <option value="">Выберите на схеме</option>
                    {label.lineIds.map((id) => {
                      const index = result.lines.findIndex((line) => line.id === id)
                      const line = result.lines[index]
                      return (
                        line && (
                          <option key={id} value={id}>
                            Линия {index + 1} · {line.start.map(Math.round).join(", ")} →{" "}
                            {line.end.map(Math.round).join(", ")}
                          </option>
                        )
                      )
                    })}
                  </select>
                </label>
                <label>
                  Единица измерения
                  <select
                    value={value.unit || ""}
                    onChange={(event) => change({ unit: event.target.value as Unit })}
                  >
                    <option value="">Уточните единицу</option>
                    {Object.entries(units).map(([id, name]) => (
                      <option key={id} value={id}>
                        {name}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={!!value.ignored}
                onChange={(event) => change({ ignored: event.target.checked })}
              />
              Это не размер, исключить подпись
            </label>
            {!value.ignored && !dimensionsReviewed({ ...result, labels: [label] }, choices) && (
              <p role="alert">Проверьте отрезок и единицу измерения</p>
            )}
          </section>
        )
      })}
    </>
  )
}
