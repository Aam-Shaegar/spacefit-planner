import { embedded, frameSession } from "./frame"
import type { Job } from "./types"

export class RequestError extends Error {
  constructor(
    public status: number,
    message: string,
    public current?: string,
  ) {
    super(message)
  }
}

export async function api<T>(
  url: string,
  method = "GET",
  body?: unknown,
  project?: string,
  key?: string,
  signal?: AbortSignal,
  comparison?: string,
): Promise<T> {
  const headers = new Headers()
  const frame = await frameSession()
  if (frame) headers.set("Authorization", "Widget " + frame.token)
  if (project) headers.set("X-Project-Id", project)
  if (key) headers.set("Idempotency-Key", key)
  if (comparison) headers.set("X-Comparison-Id", comparison)
  if (body !== undefined && !(body instanceof Blob)) headers.set("Content-Type", "application/json")
  let response: Response
  try {
    response = await fetch("/api/v1" + url, {
      method,
      headers,
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
      signal,
      credentials: embedded ? "omit" : "same-origin",
    })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new RequestError(0, "Связь прервалась. Проверьте подключение и повторите.")
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const field = data.errors?.[0]?.field
    throw new RequestError(
      response.status,
      (data.detail || "Сервис недоступен. Попробуйте ещё раз.") + (field ? " (" + field + ")" : ""),
      data.current,
    )
  }
  if (response.status === 204) return undefined as T
  if (
    response.headers.get("content-type")?.startsWith("image/") ||
    response.headers.get("content-type") === "application/pdf"
  )
    return (await response.blob()) as T
  return (await response.json()) as T
}
export const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

export async function waitJob(id: string, project: string): Promise<Job> {
  const deadline = Date.now() + 1000 * 90
  while (Date.now() < deadline) {
    const job = await api<Job>("/jobs/" + id, "GET", undefined, project)
    if (job.state === "complete") return job
    if (job.state === "failed" || job.state === "cancelled")
      throw new Error("Задание не выполнено. Повторите операцию.")
    await pause(450)
  }
  throw new Error("Обработка длится дольше обычного. Проверьте состояние позже.")
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : "Не удалось выполнить действие"
}

export function download(data: Blob, name: string) {
  const url = URL.createObjectURL(data)
  const a = document.createElement("a")
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}
