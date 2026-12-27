import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ReactNode,
} from "react"
import { BadgeCheck, CircleAlert, CircleHelp, LoaderCircle, Ruler, X } from "lucide-react"
import { names, type Status } from "./types"

export function IconButton({
  label,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      {...rest}
      className={"icon " + (rest.className || "")}
    >
      {children}
    </button>
  )
}

export function Modal({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string
  children: ReactNode
  onClose: () => void
  wide?: boolean
}) {
  const element = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const dialog = element.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={element}
      aria-label={title}
      className={wide ? "wide" : ""}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(e) => {
        if (e.target === element.current) onClose()
      }}
    >
      <div className="dialog-content">
        <div className="modal-head">
          <h2>{title}</h2>
          <IconButton label="Закрыть" onClick={onClose}>
            <X />
          </IconButton>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function Measure({
  label,
  value,
  onChange,
  min = 0,
  max = 100000,
  step = 1,
  unit = "см",
  factor = 10,
  readOnly = false,
}: {
  label: string
  value: number
  onChange: (n: number) => void
  min?: number
  max?: number
  step?: number
  unit?: string
  factor?: number
  readOnly?: boolean
}) {
  const [raw, setRaw] = useState(String(value / factor))
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (document.activeElement !== input.current) setRaw(String(value / factor))
  }, [value, factor])
  return (
    <label className="measure">
      <span>{label}</span>
      <div className="number">
        <input
          type="number"
          inputMode="decimal"
          ref={input}
          aria-label={label}
          value={raw}
          min={min / factor}
          max={max / factor}
          step={step / factor}
          readOnly={readOnly}
          required
          onChange={(event) => {
            const text = event.target.value
            setRaw(text)
            const next = Math.round(Number(text) * factor)
            if (text.length && next >= min && next <= max) onChange(next)
          }}
          onBlur={() => setRaw(String(value / factor))}
        />
        {unit && <span>{unit}</span>}
      </div>
    </label>
  )
}

export function Badge({ status }: { status: Status }) {
  const Mark = {
    verified: BadgeCheck,
    needs_measurement: Ruler,
    conflict: CircleAlert,
    unresolved: CircleHelp,
  }[status]
  return (
    <span className={"badge " + status}>
      <Mark size={15} />
      {names[status]}
    </span>
  )
}
export function Busy({ text = "Идёт расчёт" }: { text?: string }) {
  return (
    <span className="busy" role="status">
      <LoaderCircle className="spin" size={18} />
      {text}
    </span>
  )
}
export function Notice() {
  return (
    <p className="small note">
      Проверяем один уровень по указанным размерам. Высоту, занос через лестницу, отклонения после
      отделки и возможность перепланировки проверьте отдельно.
    </p>
  )
}
export function Switch({
  checked,
  onChange,
  label,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  label: string
}) {
  return (
    <button
      type="button"
      className="switch-row"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
    >
      <span>{label}</span>
      <i />
    </button>
  )
}
