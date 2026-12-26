import { useId, useRef, useState, type PointerEvent } from "react"
import { ChevronDown, Layers3, Maximize, Minus, Plus, RotateCw, Scan, X } from "lucide-react"
import { artSize, Chair, FurnitureArt } from "./FurnitureArt"
import {
  size,
  type Item,
  type Placement,
  type Plan,
  type Point,
  type Position,
  type Snapshot,
} from "./types"
import { IconButton, Switch } from "./ui"
import type { Layer } from "./Source"

type EditorProps = {
  plan: Plan
  items?: Item[]
  positions?: Placement[]
  result?: Snapshot
  dirty?: boolean
  selected?: string
  onSelect?: (id: string) => void
  onPlace?: (id: string, p: Position) => void
  source?: Layer
  mini?: boolean
  inline?: boolean
}

export function positionsOf(items: Item[], selected: Placement[]): Placement[] {
  return items.flatMap((item) => {
    const pos = item.fixed || selected.find((position) => position.itemId === item.id)
    return pos ? [{ ...pos, itemId: item.id }] : []
  })
}

function bounds(plan: Plan) {
  const vertices = plan.rooms.flatMap((room) => room.outline)
  return [Math.max(1, ...vertices.map((p) => p[0])), Math.max(1, ...vertices.map((p) => p[1]))]
}

export function PlanEditor({
  plan,
  items = [],
  positions = [],
  result,
  selected,
  onPlace,
  onSelect,
  dirty = false,
  source,
  mini = false,
  inline = false,
}: EditorProps) {
  const scene = useRef<SVGGElement>(null)
  const [zoom, setZoom] = useState(1)
  const [rotation, setRotation] = useState(0)
  const [full, setFull] = useState(false)
  const [layers, setLayers] = useState(false)
  const [visible, setVisible] = useState({
    zones: true,
    route: true,
    sizes: true,
    background: true,
    walls: true,
    furniture: true,
  })
  const [preview, setPreview] = useState<Placement | null>(null)
  const drag = useRef<{ start: Point; pos: Placement; last: Position; changed: boolean } | null>(null)
  const arrow = useId()
  const [w, h] = bounds(plan)
  const scale = Math.max(w, h) / 4500
  const unit = mini ? Math.max(w, h) / 3000 : scale
  const wall = (mini ? 130 : 104) * unit
  const calibration = plan.calibration
  const support =
    source && calibration
      ? Math.max(
          calibration.originPx[0] * calibration.xMmPx,
          (source.widthPx - calibration.originPx[0]) * calibration.xMmPx - w,
          calibration.originPx[1] * calibration.yMmPx - h,
          (source.heightPx - calibration.originPx[1]) * calibration.yMmPx,
        )
      : 0
  const outerPad = Math.max((mini ? 160 : inline ? 510 : 820) * scale, support * 1.14)
  const left = rotation % 180 ? h : w
  const top = rotation % 180 ? w : h
  const viewWidth = (left + outerPad * 2) / zoom
  const viewHeight = (top + outerPad * (mini || source ? 2 : 1.55)) / zoom
  const frame = [w / 2 - viewWidth / 2, h / 2 - viewHeight / 2, viewWidth, viewHeight].join(" ")
  const track = result?.trajectory || []
  const color = result?.status === "verified" ? "#088c71" : "#b4661e"
  const pathPoints = (points: Point[]) => points.map(([x, y]) => x + "," + (h - y)).join(" ")
  const cursor = (e: PointerEvent): Point => {
    const transform = scene.current!.getScreenCTM()!
    const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(transform.inverse())
    return [pt.x, h - pt.y]
  }
  const length = (value: number) => Math.round(value / 10) * 10
  const output = positionsOf(items, positions)
  const draw = (pos: Placement, index: number) => {
    const item = items.find((i) => i.id === pos.itemId)
    if (!item) return null
    const here = pos.itemId === preview?.itemId ? preview : pos
    const { widthMm: width, depthMm: depth, frontMm: front, id } = item
    const [pw, ph] = here.angle % 180 ? [depth, width] : [width, depth]
    const tx = here.x + pw / 2,
      ty = h - here.y - ph / 2
    const label = item.name + " " + size(width) + " на " + size(depth) + " см"
    const active = selected === id && !mini
    return (
      <g
        key={id}
        className={"plan-object" + (onPlace ? " movable" : "") + (active ? " selected" : "")}
        role={onSelect ? "button" : undefined}
        aria-label={label}
        tabIndex={onSelect ? 0 : undefined}
        transform={
          "translate(" +
          tx +
          " " +
          ty +
          ") rotate(" +
          -here.angle +
          ") translate(" +
          -width / 2 +
          " " +
          -depth / 2 +
          ")"
        }
        onPointerDown={(event) => {
          if (!onPlace || event.button !== 0) return
          const start = cursor(event)
          event.currentTarget.setPointerCapture(event.pointerId)
          drag.current = { start, pos, last: pos, changed: false }
        }}
        onPointerMove={(event) => {
          const state = drag.current
          if (!state || state.pos.itemId !== id || !onPlace) return
          const pt = cursor(event)
          const dx = length(pt[0] - state.start[0]),
            dy = length(pt[1] - state.start[1])
          if (!state.changed && Math.abs(dx) + Math.abs(dy) < 20) return
          state.changed = true
          state.last = {
            roomId: pos.roomId,
            x: Math.round(pos.x + dx),
            y: Math.round(pos.y + dy),
            angle: pos.angle,
          }
          setPreview({ ...state.last, itemId: id })
        }}
        onPointerUp={(event) => {
          const state = drag.current
          drag.current = null
          setPreview(null)
          if (event.currentTarget.hasPointerCapture(event.pointerId))
            event.currentTarget.releasePointerCapture(event.pointerId)
          if (state?.changed) onPlace?.(id, state.last)
          else onSelect?.(id)
        }}
        onPointerCancel={() => {
          drag.current = null
          setPreview(null)
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault()
            onSelect?.(id)
            return
          }
          if (!onPlace) return
          const steps: Record<string, Point> = {
            ArrowLeft: [-1, 0],
            ArrowRight: [1, 0],
            ArrowDown: [0, -1],
            ArrowUp: [0, 1],
          }
          if (!steps[event.key]) return
          event.preventDefault()
          const [x, y] = steps[event.key]
          const d = (rotation * Math.PI) / 180
          const amount = event.shiftKey ? 100 : 10
          onPlace(id, {
            x: pos.x + Math.round(amount * (x * Math.cos(d) - y * Math.sin(d))),
            y: pos.y + Math.round(amount * (x * Math.sin(d) + y * Math.cos(d))),
            roomId: pos.roomId,
            angle: pos.angle,
          })
        }}
      >
        <title>{label}</title>
        {front > 0 && visible.zones && (
          <g>
            <rect
              x={0}
              y={depth}
              width={width}
              height={front}
              rx={24}
              stroke="#9587d3"
              strokeWidth={8 * unit}
              strokeDasharray={36 * unit + " " + 28 * unit}
              fill={mini ? "#eeebff" : "url(#stripe)"}
            />
            {item.kind === "desk" && !mini && (
              <g
                transform={
                  "translate(" +
                  width / 2 +
                  " " +
                  (depth + front * 0.1) +
                  ") scale(" +
                  Math.min(1, front / 520, width / 600) +
                  ")"
                }
              >
                <Chair />
              </g>
            )}
          </g>
        )}
        {mini ? (
          <rect
            width={width}
            height={depth}
            fill={item.kind === "sofa" ? "#aca3ea" : "#e6bb8d"}
            stroke={item.kind === "sofa" ? "#6e60af" : "#bc9878"}
            strokeWidth={26 * scale}
            rx={60 * scale}
          />
        ) : (
          <>
            <g filter="url(#drop)">
              <svg
                width={width}
                height={depth}
                viewBox={artSize[item.kind]}
                preserveAspectRatio="none"
                style={{ overflow: "visible" }}
              >
                <FurnitureArt kind={item.kind} alternate={index % 2 === 0} />
              </svg>
            </g>
            <rect
              className="focus-ring"
              x={-15}
              y={-15}
              width={width + 30}
              height={depth + 30}
              rx={45}
              fill="none"
              strokeWidth={20 * unit}
              stroke="#6749ea"
              opacity={active ? 1 : 0}
            />
            {item.fixed && (
              <g
                transform={
                  "translate(" +
                  (width - 46 * unit) +
                  " " +
                  (depth - 49 * unit) +
                  ") scale(" +
                  unit +
                  ")"
                }
              >
                <circle r="100" fill="#5842d5" stroke="white" strokeWidth="13" />
                <path
                  d="M-26 -12 V-27 A26 26 0 0 1 26 -27 V-12"
                  fill="none"
                  stroke="white"
                  strokeWidth="12"
                />
                <rect x="-42" y="-16" width="84" height="60" rx="14" fill="white" />
              </g>
            )}
          </>
        )}
      </g>
    )
  }
  const displayTrack = visible.route && track.length > 1 && !dirty && !preview
  const midpoint =
    track.length === 2 ? [(track[0][0] + track[1][0]) / 2, h - (track[0][1] + track[1][1]) / 2] : null
  const renderDimension = (value: number, offsetX: number, offsetY: number, angle: number) => {
    const margin = 222 * unit
    const gap = angle
      ? plan.doors.find(
          (d) => d.start[0] === w && d.end[0] === w && ["entrance", "balcony"].includes(d.id),
        )
      : null
    const middle = gap ? (gap.start[1] + gap.end[1]) / 2 : 0
    const labelX = gap ? (middle < value / 2 ? (middle + value) / 2 : middle / 2) : value / 2
    const baseline = -margin * 0.72
    const skip = gap
      ? " H" +
        Math.max(0, middle - 220 * unit) +
        " M" +
        Math.min(value, middle + 220 * unit) +
        " " +
        baseline
      : ""
    return (
      <g transform={"translate(" + offsetX + " " + offsetY + ") rotate(" + angle + ")"}>
        <path
          d={
            "M0 0 V" +
            -margin +
            " M" +
            value +
            " 0 V" +
            -margin +
            " M0 " +
            baseline +
            skip +
            " H" +
            value
          }
          stroke="#9299a8"
          strokeWidth={7 * unit}
          fill="none"
        />
        {[0, value].map((x) => (
          <path
            key={x}
            d={
              "M" +
              (x - 32 * unit) +
              " " +
              (-margin * 0.72 + 35 * unit) +
              "l" +
              64 * unit +
              " " +
              -70 * unit
            }
            stroke="#737c90"
            strokeWidth={10 * unit}
          />
        ))}
        <rect
          x={labelX - 321 * unit}
          y={-margin * 0.72 - 97 * unit}
          width={642 * unit}
          height={194 * unit}
          rx={48 * unit}
          fill="#f3f5f9"
        />
        <text
          x={labelX}
          y={-margin * 0.72 + 35 * unit}
          textAnchor="middle"
          fill="#545e75"
          fontSize={132 * unit}
          fontWeight="550"
        >
          {size(value)} см
        </text>
      </g>
    )
  }
  const diagram = (
    <svg
      className="diagram"
      viewBox={frame}
      role={mini ? "img" : "group"}
      aria-label={"План в масштабе. " + plan.title}
    >
      <defs>
        <marker
          id={arrow}
          viewBox="0 0 12 12"
          markerWidth="7"
          markerHeight="7"
          refX="10"
          refY="6"
          orient="auto-start-reverse"
        >
          <path d="M1 1L11 6L1 11 Z" fill={color} />
        </marker>
      </defs>
      <g ref={scene} transform={"rotate(" + rotation + " " + w / 2 + " " + h / 2 + ")"}>
        {source && visible.background && plan.calibration && (
          <image
            href={source.url}
            x={-plan.calibration.originPx[0] * plan.calibration.xMmPx}
            y={h - plan.calibration.originPx[1] * plan.calibration.yMmPx}
            width={source.widthPx * plan.calibration.xMmPx}
            height={source.heightPx * plan.calibration.yMmPx}
            preserveAspectRatio="none"
            opacity=".72"
          />
        )}
        <g
          visibility={visible.walls ? "visible" : "hidden"}
          opacity={source && visible.background ? 0.68 : 1}
        >
          {plan.rooms.map((room) => (
            <g key={room.id}>
              <polygon
                points={pathPoints(room.outline)}
                stroke="#313746"
                strokeWidth={wall}
                fill={source && visible.background ? "#fffbef44" : mini ? "#fffaf3" : "url(#floor)"}
                strokeLinejoin="miter"
              />
            </g>
          ))}
          {plan.windows.map((window) => (
            <g key={window.id}>
              {[wall + 5, wall * 0.65, wall * 0.1].map((s, i) => (
                <line
                  key={i}
                  x1={window.start[0]}
                  y1={h - window.start[1]}
                  x2={window.end[0]}
                  y2={h - window.end[1]}
                  stroke={["#5982a2", "#d8f1ff", "#709fbd"][i]}
                  strokeWidth={s}
                />
              ))}
              {[0.33, 0.67].map((t) => {
                const x = window.start[0] * (1 - t) + window.end[0] * t
                const y = h - (window.start[1] * (1 - t) + window.end[1] * t)
                return (
                  <rect
                    key={t}
                    x={x - 13 * unit}
                    y={y - wall / 2}
                    width={26 * unit}
                    height={wall}
                    fill="#698ea6"
                    transform={
                      "rotate(" + (window.start[0] === window.end[0] ? 90 : 0) + " " + x + " " + y + ")"
                    }
                  />
                )
              })}
            </g>
          ))}
          {plan.doors.map((d) => {
            const [x, y] = d.start,
              [j, k] = d.end
            const a = (d.swing * d.angle * Math.PI) / 180
            const ex = x + (j - x) * Math.cos(a) - (k - y) * Math.sin(a),
              ey = y + (j - x) * Math.sin(a) + (k - y) * Math.cos(a)
            const length = Math.hypot(j - x, k - y)
            return (
              <g key={d.id}>
                <line x1={x} y1={h - y} x2={j} y2={h - k} stroke="#fffaf2" strokeWidth={wall + 3} />
                {d.swing !== 0 && (
                  <path
                    d={
                      "M" +
                      x +
                      " " +
                      (h - y) +
                      " L" +
                      ex +
                      " " +
                      (h - ey) +
                      " A" +
                      length +
                      " " +
                      length +
                      " 0 0 " +
                      (d.swing === 1 ? 1 : 0) +
                      " " +
                      j +
                      " " +
                      (h - k) +
                      "Z"
                    }
                    fill="#f4ad5b35"
                    stroke="#af7943"
                    strokeWidth={11 * unit}
                    strokeDasharray={36 * unit + " " + 18 * unit}
                  />
                )}
              </g>
            )
          })}
          {plan.obstacles.map((o) => (
            <polygon
              key={o.id}
              points={pathPoints(o.outline)}
              fill="#c7c9d1"
              stroke="#576070"
              strokeWidth={15 * unit}
            />
          ))}
        </g>
        {!mini && visible.sizes && (
          <>
            {renderDimension(w, 0, -122 * unit, 0)}
            {renderDimension(h, w + 490 * unit, h, -90)}
          </>
        )}
        {displayTrack && (
          <>
            <polyline
              points={pathPoints(track)}
              stroke={color}
              opacity=".09"
              strokeWidth={result!.route.widthMm}
              strokeLinejoin="round"
              fill="none"
            />
            <polyline
              points={pathPoints(track)}
              stroke={color}
              strokeWidth={(mini ? 58 : 25) * unit}
              strokeDasharray={110 * unit + " " + 68 * unit}
              strokeLinecap="round"
              markerEnd={mini ? undefined : "url(#" + arrow + ")"}
              fill="none"
            />
          </>
        )}
        {visible.furniture && output.map(draw)}
        {!mini && displayTrack && midpoint && result?.clearanceMm && (
          <g transform={"translate(" + midpoint[0] + " " + midpoint[1] + ") scale(" + unit + ")"}>
            <rect
              x="-390"
              y="-152"
              width="780"
              height="304"
              rx="152"
              fill={color}
              stroke="#fff"
              strokeWidth="18"
            />
            <text y="54" textAnchor="middle" fill="white" fontWeight="640" fontSize="152">
              {size(result.clearanceMm.lowerBound)} см
            </text>
          </g>
        )}
        {!mini &&
          !inline &&
          plan.doors
            .filter((d) => d.id === "entrance" || d.id === "balcony")
            .map((d) => {
              if (d.start[0] !== d.end[0]) return null
              const x = d.start[0] + (d.start[0] < w / 2 ? -343 : 347) * unit,
                y = h - (d.start[1] + d.end[1]) / 2
              return (
                <g key={d.id} transform={"translate(" + x + " " + y + ") scale(" + unit + ")"}>
                  <rect
                    x="-260"
                    y="-132"
                    width="520"
                    height="264"
                    rx="72"
                    stroke="#dde2e8"
                    strokeWidth="9"
                    fill="#fff"
                  />
                  <text textAnchor="middle" y={41} fill="#424c5d" fontSize={113} fontWeight="570">
                    {d.id === "entrance" ? "Вход" : "Балкон"}
                  </text>
                </g>
              )
            })}
      </g>
    </svg>
  )
  if (mini || inline) return diagram
  return (
    <div
      className={"board" + (full ? " fullscreen" : "")}
      onKeyDown={(e) => {
        if (e.key === "Escape") setFull(false)
      }}
    >
      {diagram}
      <div className="canvas-controls">
        <div className="control-group">
          <button className="text-icon" onClick={() => setLayers(!layers)} aria-expanded={layers}>
            <Layers3 size={17} /> Слои <ChevronDown size={15} />
          </button>
        </div>
        {layers && (
          <div className="layer-pop">
            {(["walls", "sizes", "route", "furniture", "zones", "background"] as const)
              .filter((k) => k !== "background" || source)
              .map((k) => (
                <Switch
                  key={k}
                  label={
                    {
                      walls: "Стены и проёмы",
                      furniture: "Мебель",
                      sizes: "Размеры",
                      route: "Маршрут",
                      zones: "Зоны мебели",
                      background: "Исходник",
                    }[k]
                  }
                  checked={visible[k]}
                  onChange={(next) => setVisible({ ...visible, [k]: next })}
                />
              ))}
          </div>
        )}
        <div className="control-group">
          <IconButton
            label="Уменьшить"
            disabled={zoom <= 0.6}
            onClick={() => setZoom(Math.max(0.6, zoom - 0.2))}
          >
            <Minus />
          </IconButton>
          <button
            className="zoom"
            title="По размеру экрана"
            onClick={() => {
              setZoom(1)
              setRotation(0)
            }}
          >
            {Math.round(zoom * 100)}%
          </button>
          <IconButton
            label="Увеличить"
            disabled={zoom >= 2.8}
            onClick={() => setZoom(Math.min(2.8, zoom + 0.2))}
          >
            <Plus />
          </IconButton>
        </div>
        <div className="control-group">
          <IconButton label="Повернуть вид" onClick={() => setRotation((rotation + 90) % 360)}>
            <RotateCw />
          </IconButton>
          <IconButton label={full ? "Свернуть" : "На весь экран"} onClick={() => setFull(!full)}>
            {full ? <X /> : zoom !== 1 ? <Scan /> : <Maximize />}
          </IconButton>
        </div>
      </div>
    </div>
  )
}
