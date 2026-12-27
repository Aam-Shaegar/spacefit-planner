import { useEffect, useRef, useState } from "react"
import { ShieldCheck } from "lucide-react"
import { api, message } from "./api"
import type { Session } from "./types"

type Setup = { seed: string; qr: string; id: string }

function EnrollmentCode({ data }: { data: string }) {
  const box = useRef<HTMLDivElement>(null)
  const [modules, scale] = useState(0)
  const [limit, resize] = useState(0)
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect.width))
    observer.observe(box.current!)
    return () => observer.disconnect()
  }, [])
  const pixels = modules && Math.min(5, Math.floor(limit / modules))
  return (
    <div ref={box} className="enroll-frame">
      <img
        className="enroll-qr"
        width={pixels ? pixels * modules : 218}
        height={pixels ? pixels * modules : 218}
        onLoad={(event) => scale(event.currentTarget.naturalWidth / 6)}
        alt="QR-код для добавления учётной записи"
        src={"data:image/png;base64," + data}
      />
    </div>
  )
}

export function JoinTeam({ name, joined }: { name: string; joined: (info: Session) => void }) {
  const [code, setCode] = useState("")
  const [setup, set] = useState<Setup>()
  const [error, warn] = useState("")
  const [busy, wait] = useState(false)
  useEffect(() => {
    if (!setup) return
    const handle = window.setTimeout(() => {
      set(undefined)
      setCode("")
      warn("Срок настройки истёк. Введите код приглашения заново.")
    }, 600000)
    return () => window.clearTimeout(handle)
  }, [setup])
  return (
    <form
      className="staff-box invite-code"
      onSubmit={async (e) => {
        e.preventDefault()
        if (busy) return
        wait(true)
        warn("")
        try {
          if (!setup) {
            set(await api<Setup>("/auth/register", "POST", { code: code.trim() }))
            setCode("")
          } else {
            await api("/auth/register/confirm", "POST", { id: setup.id, code })
            set(undefined)
            setCode("")
            const session = await api<Session>("/session", "POST")
            if (session.elevated && session.role) joined(session)
            else warn("Обновите страницу для входа в кабинет")
          }
        } catch (error) {
          warn(message(error))
        } finally {
          wait(false)
        }
      }}
    >
      <h3>
        <ShieldCheck size={19} />
        Доступ в «{name}»
      </h3>
      {!setup ? (
        <>
          <p>Введите код, который вам передал администратор. Приглашение действует 24 часа.</p>
          <label>
            Код приглашения
            <input
              key="invite"
              type="text"
              required
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              minLength={32}
              maxLength={32}
              value={code}
              onChange={(e) => setCode(e.target.value.trim())}
            />
          </label>
        </>
      ) : (
        <>
          <p>
            Откройте приложение для одноразовых кодов и отсканируйте QR-код. Подтвердите настройку в
            течение 10 минут.
          </p>
          <EnrollmentCode data={setup.qr} />
          <details>
            <summary>Ввести ключ вручную</summary>
            <p>Добавьте аккаунт по времени. Сохраните этот ключ только в своём приложении.</p>
            <input
              aria-label="Ключ приложения"
              readOnly
              value={setup.seed}
              onFocus={(e) => e.target.select()}
              autoComplete="off"
            />
          </details>
          <label>
            Код из приложения
            <input
              key="otp"
              autoComplete="one-time-code"
              inputMode="numeric"
              pattern="[0-9]{6}"
              maxLength={6}
              required
              value={code}
              onChange={(e) => setCode(e.target.value.trim())}
              placeholder="6 цифр"
            />
          </label>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <button className="primary" type="submit" disabled={busy || code.length !== (setup ? 6 : 32)}>
        {setup ? "Войти в кабинет" : "Подключить приложение"}
      </button>
      {setup && (
        <button
          className="link"
          disabled={busy}
          type="button"
          onClick={() => {
            set(undefined)
            setCode("")
            warn("")
          }}
        >
          Начать заново
        </button>
      )}
    </form>
  )
}
