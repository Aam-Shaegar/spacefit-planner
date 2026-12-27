import { useState, type MouseEvent } from "react"
import { FilePlus2, ScanLine, PencilRuler } from "lucide-react"
import { api, message, waitJob } from "./api"
import {
  ConfirmDimensions,
  dimensionsReviewed,
  LineOverlay,
  type Choices,
  type Extraction,
} from "./Dimensions"
import {
  Selection,
  Thumbnail,
  useImage,
  whole,
  type Control,
  type Crop,
  type Measurements,
  type Underlay,
  type PageRef,
} from "./Source"
import { Busy, Measure } from "./ui"
import { size, type Asset, type Plan, type Point, type Started } from "./types"

type Estimate = {
  status: "ready" | "needs_measurement"
  divergence: number | null
  toleranceMm: number | null
  reasons: string[]
  proposed: Plan | null
}
type Reading = { result: Extraction; id: string }
type Props = {
  recognition: boolean
  project: string
  asset: Asset
  back: () => void
  manual: (page: PageRef) => void
  edit: (plan: Plan, evidence: Underlay) => void
}
const control = (): Control => ({
  start: [0, 0],
  end: [0, 0],
  lengthMm: 0,
  accuracyMm: 1,
  endpointPx: 0.5,
})

export function Scan({ recognition, project, asset, back, manual, edit }: Props) {
  const [page, current] = useState(0)
  const [crop, change] = useState<Crop>(whole)
  const [prediction, set] = useState<Reading>()
  const [error, fail] = useState("")
  const [busy, wait] = useState("")
  const [source, assign] = useState(
    asset.mime === "application/pdf" ? "pdf" : asset.mime === "image/jpeg" ? "photo" : "scan",
  )
  const request = { assetId: asset.id, page, crop, source }
  const image = useImage(
    project,
    prediction ? request : { ...request, crop: { ...whole, rotation: crop.rotation } },
  )
  async function recognize() {
    wait("Распознаём стены и размеры")
    fail("")
    try {
      const job = await api<Started>("/extractions", "POST", request, project)
      await waitJob(job.id, project)
      const result = await api<Extraction>("/extractions/" + job.id, "GET", undefined, project)
      set({ result, id: job.id })
    } catch (e) {
      fail(message(e) + " Можно перенести размеры вручную. Поиск по каталогу доступен.")
    } finally {
      wait("")
    }
  }
  if (prediction)
    return (
      <Calibration
        reading={prediction}
        request={request}
        project={project}
        url={image.url}
        error={image.error}
        edit={edit}
        manual={manual}
        back={() => set(undefined)}
      />
    )
  return (
    <div className="import-grid">
      <div className="paper">
        <div className="pages">
          {asset.pages.map((_, index) => (
            <button
              key={index}
              disabled={!!busy}
              aria-pressed={index === page}
              onClick={() => {
                current(index)
                change(whole)
                fail("")
              }}
            >
              <Thumbnail project={project} assetId={asset.id} page={index} />
              {index + 1}
            </button>
          ))}
        </div>
        {image.url ? (
          <fieldset disabled={!!busy} className="form">
            <Selection
              url={image.url}
              size={asset.pages[page]}
              crop={crop}
              change={(value) => {
                if (!busy) change(value)
              }}
            />
          </fieldset>
        ) : image.error ? (
          <p role="alert">{image.error}</p>
        ) : (
          <Busy text="Открываем страницу" />
        )}
      </div>
      <div className="form">
        <h3>
          Страница {page + 1} из {asset.pages.length}
        </h3>
        {recognition && (
          <label>
            Тип исходника
            <select value={source} disabled={!!busy} onChange={(e) => assign(e.target.value)}>
              {asset.mime === "application/pdf" && <option value="pdf">Чертёж PDF</option>}
              <option value="scan">Скан</option>
              <option value="photo">Фотография</option>
            </select>
          </label>
        )}
        <p>
          Выделите квартиру рамкой на странице. Включите в неё две размерные линии по разным осям. Можно
          указать границы числами.
        </p>
        {recognition ? (
          <button
            className="primary"
            disabled={
              !!busy || !image.url || crop.right - crop.left < 0.02 || crop.bottom - crop.top < 0.02
            }
            onClick={recognize}
          >
            {busy ? (
              <Busy text={busy} />
            ) : (
              <>
                <ScanLine size={17} />
                Распознать план
              </>
            )}
          </button>
        ) : (
          <p className="sub">
            Сверяйте размеры с чертежом при вводе. Автоматическое распознавание не подключено.
          </p>
        )}
        {error && <p role="alert">{error}</p>}
        <button className={recognition ? "secondary" : "primary"} onClick={() => manual(request)}>
          <FilePlus2 size={17} />
          Ввести размеры вручную
        </button>
        <button className="link" onClick={back}>
          Другой файл
        </button>
      </div>
    </div>
  )
}
type RecoveryProps = Pick<Props, "project" | "edit" | "manual"> & { metadata: Underlay }
export function Recovery({ metadata, project, edit, manual }: RecoveryProps) {
  const [prediction, set] = useState<Reading>()
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  const image = useImage(project, metadata.request)
  const open = async () => {
    if (!metadata.recheckId) return
    wait(true)
    fail("")
    try {
      const id = metadata.recheckId
      await waitJob(id, project)
      const result = await api<Extraction>("/extractions/" + id, "GET", undefined, project)
      set({ result, id })
    } catch (error) {
      fail(message(error))
    } finally {
      wait(false)
    }
  }
  if (prediction)
    return (
      <Calibration
        reading={prediction}
        request={metadata.request}
        project={project}
        url={image.url}
        error={image.error}
        manual={manual}
        edit={edit}
        back={() => set(undefined)}
        backLabel="К повторной проверке"
      />
    )
  return (
    <section className="form">
      <h3>Нужно повторно проверить размеры</h3>
      <p>
        Прежний результат распознавания отозван. Архивная схема больше не участвует в подборе. Сверьте
        заново подписи, отрезки и проёмы или введите размеры вручную.
      </p>
      {metadata.recheckId && (
        <button className="primary" onClick={() => void open()} disabled={busy}>
          {busy ? <Busy text="Ждём повторное распознавание" /> : "Открыть новое распознавание"}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      <button className="secondary" onClick={() => manual(metadata.request)}>
        Ввести размеры вручную
      </button>
    </section>
  )
}

type CalibrationProps = Pick<Props, "project" | "edit" | "manual" | "back"> & {
  reading: Reading
  backLabel?: string
  request: PageRef
  url: string
  error: string
}
function Calibration({
  reading,
  project,
  request,
  url,
  error,
  edit,
  manual,
  back,
  backLabel,
}: CalibrationProps) {
  const { result, id } = reading
  const { widthPx: w, heightPx: h } = result
  const [values, set] = useState<Measurements>({
    marks: [control(), control()],
    choices: {},
    area: null,
    perspective: false,
  })
  const [selection, select] = useState<{ axis: number; second: boolean } | null>(null)
  const [estimate, show] = useState<Estimate>()
  const [problem, report] = useState("")
  const [busy, wait] = useState(false)
  const patch = (update: Partial<Measurements>) => {
    set({ ...values, ...update })
    show(undefined)
    report("")
  }
  const updateMark = (i: number, mark: Control) =>
    patch({ marks: values.marks.map((v, index) => (index === i ? mark : v)) })
  const bindings = (choices: Choices) => {
    const marks = [...values.marks]
    for (const label of result.labels) {
      const value = choices[label.id]
      if (!value?.unit || !value.lineId || value.ignored || value === values.choices[label.id]) continue
      const line = result.lines.find((l) => l.id === value.lineId)
      if (!line) continue
      const axis = Math.abs(line.start[0] - line.end[0]) > Math.abs(line.start[1] - line.end[1]) ? 0 : 1
      const mm = Math.round(
        Number(label.text.replace(",", ".")) * { mm: 1, cm: 10, m: 1000 }[value.unit],
      )
      if (mm > 0 && mm <= 100000)
        marks[axis] = { ...control(), start: line.start, end: line.end, lengthMm: mm }
    }
    patch({ choices, marks })
  }
  function pick(event: MouseEvent<SVGSVGElement>) {
    if (!selection || busy) return
    const { axis, second } = selection
    const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(
      event.currentTarget.getScreenCTM()!.inverse(),
    )
    const point: Point = [
      Math.round(Math.min(w, Math.max(0, p.x))),
      Math.round(Math.min(h, Math.max(0, p.y))),
    ]
    const mark = values.marks[axis]
    if (second) point[1 - axis] = mark.start[1 - axis]
    updateMark(axis, second ? { ...mark, end: point } : { ...mark, start: point, end: point })
    select(second ? null : { axis, second: true })
  }
  const complete = dimensionsReviewed(result, values.choices)
  const calculate = async () => {
    report("")
    wait(true)
    try {
      const answer = await api<Estimate>("/extractions/" + id + "/scale", "POST", values, project)
      show(answer)
    } catch (e) {
      report(message(e))
    } finally {
      wait(false)
    }
  }
  return (
    <div className="import-grid">
      <div className="paper">
        {error && <p role="alert">{error}</p>}
        <LineOverlay result={result} choices={values.choices} source={url} pick={pick}>
          {values.marks.map((mark, index) => (
            <g
              key={index}
              stroke={index ? "#027da3" : "#7e39dc"}
              fill="white"
              strokeWidth={Math.max(w, h) / 260}
            >
              <line x1={mark.start[0]} y1={mark.start[1]} x2={mark.end[0]} y2={mark.end[1]} />
              {[mark.start, mark.end].map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r={Math.max(w, h) / 110} />
              ))}
            </g>
          ))}
        </LineOverlay>
        <div className="small">
          {result.method === "vector" ? "Векторный PDF" : "Скан"} · {result.version} · {w} × {h} пикс.
        </div>
        <p role="status">
          {selection
            ? "Укажите " +
              (selection.second ? "конец" : "начало") +
              " отрезка " +
              "XY"[selection.axis] +
              " на схеме"
            : "Фиолетовые линии обозначают стены, голубые — проёмы. Проверьте внутренние грани."}
        </p>
        <div className="crop-controls">
          {["X", "Y"].map((axis, i) => (
            <button
              key={axis}
              className="secondary"
              aria-pressed={selection?.axis === i}
              onClick={() => select({ axis: i, second: false })}
            >
              <PencilRuler size={16} /> Отметить {axis}
            </button>
          ))}
        </div>
        <button className="link" onClick={back}>
          {backLabel || "Изменить область"}
        </button>
      </div>
      <div className="form">
        <h3>Проверьте масштаб</h3>
        <p>
          Привяжите подписи к линиям и проверьте единицы. Введите два известных размера по разным осям.
          Для каждого можно указать точки на изображении или числами.
        </p>
        {result.warnings.map((note) => (
          <p className="small note" key={note}>
            {note}
          </p>
        ))}
        <fieldset disabled={busy} className="form">
          <ConfirmDimensions result={result} choices={values.choices} update={bindings} />
          {values.marks.map((mark, i) => (
            <section className="inset" key={i}>
              <Measure
                label={"Длина по оси " + "XY"[i]}
                value={mark.lengthMm}
                min={2}
                onChange={(lengthMm) => updateMark(i, { ...mark, lengthMm })}
              />
              <details>
                <summary>Точки и точность · ось {"XY"[i]}</summary>
                <div className="pair">
                  {(["start", "end"] as const).flatMap((end) =>
                    ([0, 1] as const).map((axis) => (
                      <Measure
                        key={end + axis}
                        label={
                          "XY"[i] + " · " + (end === "start" ? "начало" : "конец") + " " + "xy"[axis]
                        }
                        factor={1}
                        unit="пкс"
                        value={mark[end][axis]}
                        max={axis ? h : w}
                        onChange={(v) => {
                          const point: Point = [...mark[end]]
                          point[axis] = v
                          updateMark(i, { ...mark, [end]: point })
                        }}
                      />
                    )),
                  )}
                  <Measure
                    label="Точность длины"
                    value={mark.accuracyMm}
                    max={1000}
                    unit="мм"
                    factor={1}
                    onChange={(accuracyMm) => updateMark(i, { ...mark, accuracyMm })}
                  />
                  <Measure
                    label="Ошибка точки"
                    value={mark.endpointPx * 10}
                    min={1}
                    max={200}
                    unit="пкс"
                    onChange={(n) => updateMark(i, { ...mark, endpointPx: n / 10 })}
                  />
                </div>
              </details>
            </section>
          ))}
          <label>
            Площадь по объявлению, м²
            <input
              type="number"
              placeholder="Если известна"
              min={0.01}
              max={10000}
              step=".01"
              value={values.area ?? ""}
              onChange={(e) => patch({ area: Number(e.target.value) || null })}
            />
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={values.perspective}
              onChange={(e) => patch({ perspective: e.target.checked })}
            />
            На фото заметна перспектива
          </label>
          <button
            className="primary"
            disabled={
              !complete ||
              !result.rooms.length ||
              values.marks.some(
                (m, i) => !m.lengthMm || Math.abs(m.start[i] - m.end[i]) <= 2 * m.endpointPx,
              )
            }
            onClick={calculate}
          >
            Проверить масштаб
          </button>
        </fieldset>
        {problem && <p role="alert">{problem}</p>}
        {estimate && (
          <section className="inset" role="status">
            {estimate.divergence !== null && (
              <strong>
                Расхождение{" "}
                {(estimate.divergence * 100).toLocaleString("ru-RU", { maximumFractionDigits: 2 })}%
              </strong>
            )}
            {estimate.toleranceMm !== null && (
              <p>Допуск каждой границы ±{size(estimate.toleranceMm)} см</p>
            )}
            {estimate.reasons.map((reason) => (
              <p role="alert" key={reason}>
                {reason}
              </p>
            ))}
            {estimate.proposed && (
              <button
                className="primary"
                onClick={() =>
                  edit(estimate.proposed!, {
                    predictionId: id,
                    request,
                    widthPx: w,
                    heightPx: h,
                    measures: values,
                    trainingAllowed: false,
                  })
                }
              >
                Проверить контуры и двери
              </button>
            )}
          </section>
        )}
        <button className="secondary" onClick={() => manual(request)}>
          Ввести размеры вручную
        </button>
      </div>
    </div>
  )
}
