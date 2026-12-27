export class RequestError extends Error {
  constructor(
    public status: number,
    message: string,
    public current?: string,
  ) {
    super(message)
  }
}

export async function exchange<T>(
  path: string,
  options: RequestInit,
  read: (response: Response) => Promise<T>,
): Promise<T> {
  const request = new AbortController()
  const interrupted = () => request.abort()
  const parent = options.signal
  if (parent?.aborted) interrupted()
  parent?.addEventListener("abort", interrupted, { once: true })
  const timer = window.setTimeout(interrupted, options.body instanceof Blob ? 90000 : 20000)
  try {
    const response = await fetch(path, { ...options, signal: request.signal })
    return await read(response)
  } catch (error) {
    if (parent?.aborted || error instanceof RequestError) throw error
    if (request.signal.aborted)
      throw new RequestError(0, "Время ожидания истекло. Проверьте результат перед повтором.")
    if (error instanceof SyntaxError)
      throw new RequestError(0, "Ответ сервера неполный. Обновите данные.")
    throw new RequestError(0, "Связь прервалась. Проверьте подключение и повторите.")
  } finally {
    window.clearTimeout(timer)
    parent?.removeEventListener("abort", interrupted)
  }
}
