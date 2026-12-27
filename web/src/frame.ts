import type { Session } from "./types"

const path = location.pathname.match(/^\/embed\/([a-zA-Z0-9_-]+)\/([a-zA-Z0-9_-]+)$/)
const target = new URLSearchParams(location.search).get("parent")
export const embedded = !!path
export function announce(type: "ready" | "selected" | "submitted", unitId?: string) {
  if (embedded && target && window.parent !== window)
    window.parent.postMessage(
      { type: "spacefit:" + type, version: 1, ...(unitId ? { unitId } : {}) },
      target,
    )
}
async function connect() {
  if (!path || !target || target === location.origin || window.parent === window)
    throw Error("Виджет открывается только на странице партнёра.")
  const visitor = await new Promise<string | null>((resolve, reject) => {
    const timer = setTimeout(() => {
      window.removeEventListener("message", receive)
      reject(Error("Не получено подтверждение сайта партнёра."))
    }, 8000)
    function receive(event: MessageEvent) {
      if (
        event.source !== window.parent ||
        event.origin !== target ||
        event.data?.type !== "spacefit:init" ||
        event.data?.version !== 1
      )
        return
      clearTimeout(timer)
      window.removeEventListener("message", receive)
      resolve(event.data.visitor)
    }
    window.addEventListener("message", receive)
    window.parent.postMessage({ type: "spacefit:hello", version: 1 }, target)
  })
  const response = await fetch("/api/v1/widget", {
    method: "POST",
    credentials: "omit",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ org: path[1], complexId: path[2], parent: target, visitor }),
  })
  if (!response.ok) throw Error("Проверьте доступ сайта к выбранному комплексу.")
  return (await response.json()) as { token: string; session: Session }
}

const identity = embedded
  ? connect()
      .then((data) => ({ data, error: null }))
      .catch((error: Error) => ({ error, data: null }))
  : undefined
export async function frameSession() {
  if (!identity) return
  const result = await identity
  if (result.error) throw result.error
  return result.data
}

function storage(kind: "sessionStorage" | "localStorage") {
  const temporary = new Map<string, string>()
  const memory = {
    getItem: (key: string) => temporary.get(key) ?? null,
    setItem: (key: string, value: string) => temporary.set(key, value),
    removeItem: (key: string) => temporary.delete(key),
  }
  if (embedded) return memory
  try {
    return window[kind]
  } catch {
    return memory
  }
}
export const tabStore = storage("sessionStorage")
export const draftStore = storage("localStorage")
