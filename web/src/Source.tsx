import { useEffect, useRef, useState, type PointerEvent } from "react"
import { RotateCw } from "lucide-react"
import { api, message } from "./api"
import { Busy, Measure } from "./ui"
import type { Choices } from "./Dimensions"
import type { Plan, Point, Angle } from "./types"

export type Crop = { left: number; top: number; right: number; bottom: number; rotation: Angle }
export type PageRef = { assetId: string; page: number; crop: Crop }
export type Control = {
  start: Point
  end: Point
  lengthMm: number
  accuracyMm: number
  endpointPx: number
}
export type Measurements = {
  marks: Control[]
  choices: Choices
  perspective: boolean
  area: number | null
}
export type Underlay = {
  withdrawn?: boolean
  recheckId?: string | null
  recheckState?: string | null
  request: PageRef
  widthPx: number
  heightPx: number
  predictionId: string
  measures: Measurements
  trainingAllowed: boolean
}
export type Layer = { url: string; widthPx: number; heightPx: number }
export const whole: Crop = { left: 0, top: 0, right: 1, bottom: 1, rotation: 0 }

async function cropPage(blob: Blob, crop: Crop) {
  const bitmap = await createImageBitmap(blob)
  try {
    const w = crop.rotation % 180 ? bitmap.height : bitmap.width
    const h = crop.rotation % 180 ? bitmap.width : bitmap.height
    const canvas = document.createElement("canvas")
    const x = Math.round(crop.left * w),
      y = Math.round(crop.top * h)
    canvas.width = Math.round(crop.right * w) - x
    canvas.height = Math.round(crop.bottom * h) - y
    const context = canvas.getContext("2d")
    if (!context || canvas.width < 1 || canvas.height < 1) throw Error("Проверьте границы страницы")
    context.translate(w / 2 - x, h / 2 - y)
    context.rotate((crop.rotation * Math.PI) / 180)
    context.drawImage(bitmap, -bitmap.width / 2, -bitmap.height / 2)
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((data) =>
        data ? resolve(data) : reject(Error("Не удалось открыть выбранную область")),
      ),
    )
  } finally {
    bitmap.close()
  }
}
export function useImage(project: string, page?: PageRef, thumb = false) {
  const [image, setImage] = useState({ key: "", url: "", error: "" })
  const key = page ? JSON.stringify([project, page.assetId, page.page, page.crop, thumb]) : ""
  useEffect(() => {
    if (!page) return
    const stop = new AbortController()
    let object = ""
    const get = async () => {
      const pageBlob = await api<Blob>(
        "/assets/" + page.assetId + "/" + page.page + "?thumb=" + thumb,
        "GET",
        undefined,
        project,
        undefined,
        stop.signal,
      )
      const result =
        thumb || JSON.stringify(page.crop) === JSON.stringify(whole)
          ? pageBlob
          : await cropPage(pageBlob, page.crop)
      if (stop.signal.aborted) return
      object = URL.createObjectURL(result)
      setImage({ url: object, error: "", key })
    }
    void get().catch((error) => {
      if (!stop.signal.aborted) setImage({ url: "", error: message(error), key })
    })
    return () => {
      stop.abort()
      if (object) URL.revokeObjectURL(object)
    }
  }, [key])
  return image.key === key ? image : { key, url: "", error: "" }
}

export function useSource(plan: Plan | undefined, project: string, enabled: boolean) {
  const [entry, setEntry] = useState<{ key: string; data?: Underlay; error?: string }>({ key: "" })
  const key = enabled && plan?.calibration ? project + "/" + plan.id : ""
  useEffect(() => {
    if (!key || !plan) return
    const controller = new AbortController()
    api<Underlay>(
      "/plans/" + plan.id + "/source",
      "GET",
      undefined,
      project,
      undefined,
      controller.signal,
    )
      .then((data) => {
        if (!controller.signal.aborted) setEntry({ key, data })
      })
      .catch((error) => {
        if (!controller.signal.aborted) setEntry({ key, error: message(error) })
      })
    return () => controller.abort()
  }, [key])
  const source = entry.key === key ? entry.data : undefined
  const image = useImage(project, source?.request)
  return {
    source,
    layer: source && image.url ? { ...source, url: image.url } : undefined,
    error: entry.key === key ? entry.error || image.error : "",
  }
}

export function Thumbnail({
  project,
  assetId,
  page,
}: {
  project: string
  assetId: string
  page: number
}) {
  const ref = useRef<HTMLSpanElement>(null)
  const [visible, reveal] = useState(false)
  useEffect(() => {
    const observer = new IntersectionObserver(
      (items) => {
        if (items.some((entry) => entry.isIntersecting)) {
          reveal(true)
          observer.disconnect()
        }
      },
      { rootMargin: "80px" },
    )
    observer.observe(ref.current!)
    return () => observer.disconnect()
  }, [])
  const image = useImage(project, visible ? { assetId, page, crop: whole } : undefined, true)
  return (
    <span className="thumb-page" ref={ref}>
      {image.url ? (
        <img src={image.url} alt={"Страница " + (page + 1)} />
      ) : image.error ? (
        "Ошибка"
      ) : (
        <Busy text="" />
      )}
    </span>
  )
}

function position(event: PointerEvent<SVGSVGElement>): Point {
  const scene = event.currentTarget
  const pt = new DOMPoint(event.clientX, event.clientY).matrixTransform(scene.getScreenCTM()!.inverse())
  const clamp = (n: number) => Math.round(Math.max(0, Math.min(1, n)) * 1000) / 1000
  return [clamp(pt.x / scene.viewBox.baseVal.width), clamp(pt.y / scene.viewBox.baseVal.height)]
}

export function Selection({
  url,
  size,
  crop,
  change,
}: {
  url: string
  size: Point
  crop: Crop
  change: (crop: Crop) => void
}) {
  const ref = useRef<Point | null>(null)
  const [w, h] = crop.rotation % 180 ? [size[1], size[0]] : size
  const s = Math.max(w, h) / 600
  const { left, top, right, bottom } = crop
  const label = { left: "Слева", right: "Справа", top: "Сверху", bottom: "Снизу" }
  return (
    <>
      <svg
        className="line-overlay crop-area"
        aria-label="Область квартиры"
        viewBox={"0 0 " + w + " " + h}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId)
          ref.current = position(event)
        }}
        onPointerMove={(event) => {
          if (!ref.current) return
          const [a, b] = ref.current,
            [x, y] = position(event)
          if (Math.abs(x - a) < 0.02 || Math.abs(y - b) < 0.02) return
          change({
            ...crop,
            left: Math.min(x, a),
            right: Math.max(x, a),
            top: Math.min(y, b),
            bottom: Math.max(y, b),
          })
        }}
        onPointerUp={() => (ref.current = null)}
        onPointerCancel={() => (ref.current = null)}
      >
        <image href={url} width={w} height={h} preserveAspectRatio="none" />
        <path
          fillRule="evenodd"
          fill="#22263466"
          d={
            "M0 0 H" +
            w +
            " V" +
            h +
            " H0 Z M" +
            w * left +
            " " +
            h * top +
            "H" +
            w * right +
            " V" +
            h * bottom +
            " H" +
            w * left +
            " Z"
          }
        />
        <rect
          x={w * left}
          y={h * top}
          width={w * (right - left)}
          height={h * (bottom - top)}
          stroke="#6244d9"
          strokeWidth={4 * s}
          fill="none"
        />
      </svg>
      <div className="crop-controls">
        <button
          type="button"
          className="secondary"
          onClick={() => change({ ...whole, rotation: ((crop.rotation + 90) % 360) as Angle })}
        >
          <RotateCw size={17} /> Повернуть на 90°
        </button>
        <button
          type="button"
          className="link"
          onClick={() => change({ ...whole, rotation: crop.rotation })}
        >
          Вся страница
        </button>
      </div>
      <details>
        <summary>Границы в процентах</summary>
        <div className="pair">
          {(["left", "right", "top", "bottom"] as const).map((field) => (
            <Measure
              key={field}
              label={label[field]}
              value={Math.round(1000 * crop[field])}
              max={1000}
              unit="%"
              onChange={(v) => change({ ...crop, [field]: v / 1000 })}
            />
          ))}
        </div>
      </details>
    </>
  )
}
