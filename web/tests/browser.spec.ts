import { expect, test, type Page } from "@playwright/test"
import { reloadBeforeProgress } from "./server"

const origin = process.env.SPACEFIT_ORIGIN || "http://127.0.0.1:51880"
async function ready(page: Page) {
  await page.goto(origin)
  await expect(page.getByRole("heading", { name: "Проход свободен" })).toBeVisible({ timeout: 12000 })
  await expect(page.locator(".search-action button")).toBeEnabled({ timeout: 12000 })
}
test("Поворот, увеличение, перенос, числовая позиция и отмена", async ({ page }, testInfo) => {
  await ready(page)
  await page.screenshot({ path: testInfo.outputPath("complete.png") })
  const item = page.locator(".studio").getByRole("button", { name: /^Диван 220/ })
  await page.getByLabel("Повернуть вид").click()
  await page.getByLabel("Увеличить", { exact: true }).click()
  const box = await item.locator("svg").first().boundingBox()
  if (!box) throw Error("Диван вне схемы")
  const x = box.x + box.width / 2,
    y = box.y + box.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + box.width * 0.2, y, { steps: 5 })
  await page.mouse.up()
  await expect(page.getByText("Параметры изменены")).toBeVisible()
  await expect(page.getByLabel("Скачать PDF")).toBeDisabled()
  await item.press("Shift+ArrowRight")
  await item.press("Enter")
  await expect(page.getByLabel("Координата Y")).toHaveValue("34")
  await page.getByLabel("Координата X").fill("100")
  await page.getByRole("button", { name: "Применить", exact: true }).click()
  await page.getByLabel("Отменить правку").click()
  await item.press("Enter")
  await expect(page.getByLabel("Координата X")).not.toHaveValue("100")
  await page.keyboard.press("Escape")
  await page.getByLabel("Повторить правку").click()
  await item.press("Enter")
  await expect(page.getByLabel("Координата X")).toHaveValue("100")
})
test("Ответ потерян после принятия запроса. Повтор сохраняет ключ и версию", async ({ page }) => {
  await ready(page)
  await page.getByRole("switch", { name: "Столы ближе к окну" }).click()
  const requests: string[] = []
  const responses: string[] = []
  await page.route("**/api/v1/searches", async (route) => {
    const request = route.request()
    requests.push(request.headers()["idempotency-key"] + request.postData())
    const response = await route.fetch()
    responses.push((await response.json()).id)
    if (requests.length === 1) await route.abort("failed")
    else await route.fulfill({ response })
  })
  await page.locator(".search-action button").click()
  const alert = page.getByRole("alert")
  await expect(alert).toContainText("Связь прервалась")
  await alert.getByText("Повторить").click()
  await expect(page.locator(".search-action button")).toBeEnabled({ timeout: 12000 })
  expect(requests).toHaveLength(2)
  expect(requests[0]).toBe(requests[1])
  expect(responses[0]).toBeTruthy()
  expect(responses[1]).toBe(responses[0])
  await page.getByLabel("Фильтры квартир").click()
  await page.getByLabel("Город").fill("Москва")
  await page.getByLabel("Комнаты").selectOption("0")
  await page.getByLabel("Бюджет до").fill("7990000")
  await page.getByText("Применить фильтры").click()
  await expect(page.locator(".results .count")).toHaveText("1")
  await page.reload()
  await expect(page.locator(".location")).toContainText("Москва · до 7,99 млн ₽ · Студия")
  await expect(page.getByRole("switch", { name: "Столы ближе к окну" })).not.toBeChecked()
})
test("Обновление страницы между получением списка и загрузкой чертежа сохраняет фильтры", async ({
  page,
}) => {
  await ready(page)
  let release!: () => void
  const paused = new Promise<void>((resolve) => {
    release = resolve
  })
  const details = page.waitForRequest("**/api/v1/layouts/*")
  await page.route(
    "**/api/v1/layouts/*",
    async (route) => {
      await paused
      await route.continue()
    },
    { times: 1 },
  )
  try {
    await page.getByLabel("Фильтры квартир").click()
    await page.getByLabel("Город").fill("Москва")
    await page.getByLabel("Бюджет до").fill("7990000")
    await page.getByText("Применить фильтры").click()
    await details
    await expect(page.locator(".results .count")).toHaveText("1")
    await page.reload({ waitUntil: "domcontentloaded" })
  } finally {
    release()
  }
  await expect(page.locator(".location")).toContainText("Москва · до 7,99 млн ₽")
  await expect(page.locator(".results .count")).toHaveText("1")
  await expect(page.locator(".studio .metrics")).toContainText("90 см")
})

test("Ожидание расчёта продолжается без повторной отправки поиска после обновления", async ({
  page,
}) => {
  await ready(page)
  await page.getByLabel("Фильтры квартир").click()
  await page.getByLabel("Город").fill("Москва")
  await page.getByLabel("Комнаты").selectOption("0")
  await page.getByLabel("Бюджет до").fill("7990000")
  const submitted = await reloadBeforeProgress(page, () => page.getByText("Применить фильтры").click())
  await expect(page.locator(".location")).toContainText("Москва · до 7,99 млн ₽ · Студия")
  await expect(page.locator(".results .count")).toHaveText("1")
  await expect(page.locator(".studio .metrics")).toContainText("90 см")
  expect(submitted).toEqual(["/api/v1/searches"])
})

test("Заполненное хранилище вкладки не блокирует подбор", async ({ page }) => {
  await page.addInitScript(() => {
    const save = Storage.prototype.setItem
    Storage.prototype.setItem = function (key, value) {
      if (this === sessionStorage) throw new DOMException("Недостаточно места", "QuotaExceededError")
      save.call(this, key, value)
    }
  })
  await ready(page)
  await expect(page.locator(".studio .metrics")).toContainText("90 см")
  await expect(page.getByRole("alert")).toHaveCount(0)
})

test("Повреждённый черновик не скрывает сохранённый результат", async ({ page }) => {
  await ready(page)
  await page.getByRole("switch", { name: "Столы ближе к окну" }).click()
  const key = await page.evaluate(() => {
    const draft = Object.keys(localStorage).find((key) => key.startsWith("spacefit-draft-"))
    if (!draft) throw Error("Нет черновика для проверки")
    localStorage.setItem(draft, JSON.stringify({ at: Date.now(), next: { furniture: {} } }))
    return draft
  })
  await page.reload()
  await expect(page.locator(".studio .metrics")).toContainText("90 см")
  expect(await page.evaluate((name) => localStorage.getItem(name), key)).toBeNull()
})

test("Поздний ответ по первой из двух выбранных карточек не меняет последний выбор", async ({
  page,
}) => {
  await ready(page)
  let release!: () => void
  const paused = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    "**/api/v1/layouts/*",
    async (route) => {
      await paused
      await route.continue()
    },
    { times: 1 },
  )
  const cards = page.locator(".card-main")
  const last = cards.first()
  const delayed = cards.nth(1)
  const request = page.waitForRequest("**/api/v1/layouts/*")
  try {
    await Promise.all([request, delayed.click()])
    await Promise.all([page.waitForResponse("**/api/v1/layouts/*"), last.click()])
  } finally {
    release()
  }
  const response = await (await request).response()
  await response?.finished()
  await page.reload()
  await expect(last).toHaveAttribute("aria-pressed", "true")
})

test("Пустая выдача сохраняется до сброса фильтров без нового поиска при обновлении", async ({
  page,
}) => {
  await ready(page)
  await page.getByLabel("Фильтры квартир").click()
  await page.getByLabel("Город").fill("Несуществующий город")
  await page.getByText("Применить фильтры").click()
  const clear = page.getByRole("button", { name: "Сбросить фильтры" })
  await expect(clear).toBeVisible()
  const submitted: string[] = []
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/searches")) submitted.push(request.url())
  })
  await page.reload()
  await expect(page.locator(".location")).toContainText("Несуществующий город")
  await expect(clear).toBeVisible()
  expect(submitted).toHaveLength(0)
  await clear.click()
  await expect(page.locator(".studio .metrics")).toContainText("90 см")
  await expect(clear).toHaveCount(0)
  expect(submitted).toHaveLength(1)
})
test("Скачивание закрытого PDF, просмотр и отзыв ссылки", async ({ page, browser }) => {
  await ready(page)
  await page.getByLabel("Скачать PDF").click()
  const trigger = page.waitForEvent("download")
  await page.getByRole("dialog").getByText("Скачать PDF").click()
  const download = await trigger
  expect(download.suggestedFilename()).toBe("SpaceFit-p17-4.pdf")
  expect(await download.failure()).toBeNull()
  await page.getByLabel("Поделиться", { exact: true }).click()
  await page.getByRole("button", { name: "Создать ссылку" }).click()
  const url = await page.getByLabel("Ссылка только для чтения").inputValue()
  const visitor = await browser.newPage()
  await visitor.goto(url)
  await expect(visitor.getByText("Проход подтверждён")).toBeVisible()
  await expect(visitor.getByText("Мои проекты")).toHaveCount(0)
  await page.getByRole("button", { name: "Отозвать" }).click()
  await expect(page.getByRole("button", { name: "Отозвать" })).toHaveCount(0)
  await visitor.reload()
  await expect(visitor.getByRole("alert")).toBeVisible()
  await visitor.close()
})
test("Ручной план, подтверждение, личный подбор и каталог", async ({ page }) => {
  await ready(page)
  await page.getByText("Загрузить план").click()
  await page.getByText("Ввести размеры вручную").click()
  await expect(page.getByText("Сохранить и проверить")).toBeDisabled()
  await page.getByLabel("Название плана").fill("Гостиная-7")
  await page.getByLabel("Я проверил").check()
  await page.getByText("Сохранить и проверить").click()
  await expect(page.locator(".studio h1")).toHaveText("Гостиная-7")
  await expect(page.locator(".metrics")).toContainText("90 см")
  await page.getByLabel("Редактировать стены").click()
  await page.getByLabel("Длина комнаты").fill("345")
  await page.getByLabel("Я проверил").check()
  await page.getByText("Сохранить и проверить").click()
  await expect(page.locator(".metrics")).toContainText("100 см")
  await page.getByText("К каталогу квартир").click()
  await expect(page.locator(".studio h1")).toHaveText("Студия у парка")
})

test("Долгое ожидание заканчивается, повтор использует исходный запрос", async ({ page }) => {
  await page.clock.install()
  await ready(page)
  await page.getByRole("switch", { name: "Столы ближе к окну" }).click()
  const keys: string[] = []
  let unblock!: () => void
  const pause = new Promise<void>((resolve) => {
    unblock = resolve
  })
  const blocked = page.waitForRequest("**/api/v1/searches")
  await page.route("**/api/v1/searches", async (route) => {
    keys.push(route.request().headers()["idempotency-key"])
    if (keys.length === 1) {
      await pause
      await route.abort()
    } else await route.continue()
  })
  try {
    await page.locator(".search-action button").click()
    await blocked
    await page.clock.fastForward(21000)
    const alert = page.getByRole("alert")
    await expect(alert).toContainText("Время ожидания истекло")
    unblock()
    await alert.getByText("Повторить").click()
    await expect(page.locator(".search-action button")).toBeEnabled({ timeout: 12000 })
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
  } finally {
    unblock()
  }
})
