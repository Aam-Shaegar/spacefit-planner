import { spawn } from "node:child_process"
import { createInterface } from "node:readline"
import { once } from "node:events"
import type { Page } from "@playwright/test"

export async function reloadBeforeProgress(page: Page, submit: () => Promise<void>) {
  const submitted: string[] = []
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/(searches|comparisons\/quote)$/.test(request.url()))
      submitted.push(new URL(request.url()).pathname)
  })
  let release!: () => void
  const paused = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    "**/api/v1/searches/*",
    async (route) => {
      await paused
      await route.continue()
    },
    { times: 1 },
  )
  try {
    await Promise.all([page.waitForRequest("**/api/v1/searches/*"), submit()])
    await page.reload({ waitUntil: "domcontentloaded" })
  } finally {
    release()
  }
  return submitted
}

export async function server(withModels: boolean | "storage" = false, empty = false) {
  const child = spawn(
    "python",
    [
      "-m",
      "tests.browser_server",
      ...(withModels ? [withModels === "storage" ? "--storage" : "--models"] : []),
      ...(empty ? ["--empty"] : []),
    ],
    {
      cwd: "..",
      stdio: ["pipe", "pipe", "inherit"],
    },
  )
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]()
  const read = async () => {
    const { done, value } = await lines.next()
    if (done) throw Error("Тестовый сервер недоступен")
    return value
  }
  const info = JSON.parse(await read()) as { origin: string; link: string }
  return {
    origin: info.origin,
    async arrange(scenario: "plan" | "paid") {
      child.stdin.write(scenario + "\n")
      if ((await read()) !== scenario) throw Error("Сценарий стенда не подтвердился")
    },
    async drawing(lane: "shadow" | "canary") {
      child.stdin.write(lane + "\n")
      return Buffer.from(await read(), "base64")
    },
    async loseAcknowledgement() {
      child.stdin.write("interrupt\n")
      if ((await read()) !== "interrupt") throw Error("Стенд не подготовлен")
    },
    async traceBooking() {
      child.stdin.write("trace\n")
      return JSON.parse(await read())
    },
    async factor(secret: string) {
      child.stdin.write("factor " + secret + "\n")
      return read()
    },
    async expire() {
      child.stdin.write("expire\n")
      if ((await read()) !== "expired") throw Error("Сеанс не истёк")
    },
    async renew(page: Page) {
      child.stdin.write("code\n")
      await page.getByLabel("Одноразовый код").fill(await read())
      await page.getByRole("button", { name: "Подтвердить вход" }).click()
    },
    async contact() {
      child.stdin.write("contact\n")
      return read()
    },
    async followEmail(page: Page) {
      child.stdin.write("login\n")
      const token = await read()
      await page.goto("about:blank")
      await page.goto(info.origin + "/#login=" + token)
    },
    async openAdmin(page: Page) {
      await page.goto(info.origin + "/#login=" + info.link)
      await page.getByRole("button", { name: "Кабинет", exact: true }).click()
      child.stdin.write("code\n")
      await page.getByLabel("Одноразовый код").fill(await read())
      await page.getByRole("button", { name: "Подтвердить вход" }).click()
    },
    async close() {
      const exit = once(child, "exit")
      child.stdin.end()
      if ((await exit)[0] !== 0) throw Error("Сбой остановки тестового сервера")
    },
  }
}
