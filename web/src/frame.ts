import { exchange, RequestError } from "./connection"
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
    const pilot = document.querySelector<HTMLMetaElement>('meta[name="spacefit-pilot"]')?.content
    window.parent.postMessage({ type: "spacefit:hello", version: 1, pilot }, target)
  })
  return exchange(
    "/api/v1/widget",
    {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ org: path[1], complexId: path[2], parent: target, visitor }),
    },
    async (response) => {
      if (!response.ok)
        throw new RequestError(response.status, "Проверьте доступ сайта к выбранному комплексу.")
      return (await response.json()) as { token: string; session: Session }
    },
  )
}

let identity: ReturnType<typeof connect> | undefined

export async function frameSession() {
  if (!embedded) return
  identity ??= connect().catch((error) => {
    identity = undefined
    throw error
  })
  return identity
}

function storage(kind: "sessionStorage" | "localStorage") {
  const temporary = new Map<string, string | null>()
  return {
    getItem(key: string) {
      if (embedded || temporary.has(key)) return temporary.get(key) ?? null
      try {
        return window[kind].getItem(key)
      } catch {
        return null
      }
    },
    setItem(key: string, value: string) {
      if (embedded) {
        temporary.set(key, value)
        return
      }
      try {
        window[kind].setItem(key, value)
        temporary.delete(key)
      } catch (error) {
        temporary.set(key, value)
        if (kind === "localStorage") throw error
      }
    },
    removeItem(key: string) {
      temporary.delete(key)
      if (embedded) return
      try {
        window[kind].removeItem(key)
      } catch {
        temporary.set(key, null)
      }
    },
  }
}
export const tabStore = storage("sessionStorage")
export const draftStore = storage("localStorage")
