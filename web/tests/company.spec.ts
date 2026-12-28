import { test, expect, type Locator } from "@playwright/test"
import { readFile } from "node:fs/promises"
import { server } from "./server"

async function fits(container: Locator) {
  expect(await container.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThan(3)
}

test("Настройки компании, перенос стиля, история и новый покупатель", async ({
  page,
  browser,
}, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  page.setDefaultTimeout(5800)
  const app = await server()
  const guest = await browser.newPage({ viewport: { width: 1366, height: 900 } })
  const errors: string[] = []
  for (const window of [guest, page]) window.on("pageerror", (error) => errors.push(error.message))
  try {
    await page.setViewportSize({ width: 1420, height: 940 })
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
    const field = (name: string) => cabinet.getByLabel(name, { exact: true })
    await button("Настройки").click()
    await field("Название для покупателей").fill("Тихий берег")
    await field("Компания в кабинете").fill("Бюро Тихий берег")
    await field("Подзаголовок").fill("Проверьте, как встанет ваша мебель")
    await button("Цвет #116c73").click()
    await field("Телефон").fill("+7 (000) 000-00-00")
    await field("Почта для связи").fill("office@example.org")
    await field("Сайт компании").fill("https://example.org/homes")
    await field("Часовой пояс").fill("Europe/Moscow")
    await field("Свой стартовый набор мебели").check()
    await field("Название предмета 1").fill("Угловой диван")
    await field("Ширина прохода").fill("90")
    await field("Разрешённые сайты").fill("https://example.org")
    page.once("dialog", (d) => d.dismiss())
    await button("Планировки").click()
    await expect(field("Название для покупателей")).toHaveValue("Тихий берег")
    await button("Сохранить настройки").click()
    await expect(cabinet).toContainText("Настройки организации сохранены · Версия 1")
    await expect(page).toHaveTitle("Тихий берег — Проверьте, как встанет ваша мебель")
    await cabinet.locator(".cabinet-content").evaluate((el) => el.scrollTo(0, 0))
    await page.mouse.move(0, 0)
    await page.screenshot({ path: report.outputPath("company-style.png"), animations: "disabled" })
    await fits(cabinet.locator(".cabinet-content"))
    const download = page.waitForEvent("download")
    await button("Скачать стиль").click()
    const file = await (await download).path()
    const style = JSON.parse(await readFile(file, "utf-8"))
    expect(style.brand.title).toBe("Тихий берег")
    expect(Object.keys(style).sort()).toEqual(["brand", "defaults", "image", "theme", "version"])
    expect(style.defaults.widthMm).toBe(900)
    await guest.goto(app.origin)
    await expect(guest.getByRole("link", { name: "Тихий берег, главная" })).toBeVisible()
    await expect(guest.locator(".item-row").filter({ hasText: "Угловой диван" })).toBeVisible()
    await expect(guest.locator(".studio h1")).toHaveText("Студия у парка")
    await expect(guest.locator(".result-card").first()).toBeVisible()
    await guest.screenshot({ path: report.outputPath("company-site.png") })
    await guest.getByRole("button", { name: "Помощь", exact: true }).first().click()
    const help = guest.getByRole("dialog")
    await expect(help.locator('a[href="mailto:office@example.org"]')).toBeVisible()
    await expect(help.getByText("Политика конфиденциальности")).toHaveCount(0)
    await expect(help.getByText("Условия использования")).toHaveCount(0)
    await button("Обзор").click()
    await expect(cabinet.getByText("Открыть сайт")).toBeVisible()
    await page.screenshot({ path: report.outputPath("company-overview.png"), animations: "disabled" })
    await page.setViewportSize({ width: 390, height: 844 })
    await button("Настройки").click()
    await fits(cabinet.locator(".cabinet-content"))
    await page.screenshot({ path: report.outputPath("company-mobile.png") })
    await cabinet.getByText(/История настроек/).click()
    await button("Открыть версию 0").click()
    await expect(field("Название для покупателей")).toHaveValue("SpaceFit")
    await expect(page).toHaveTitle(/Тихий берег/)
    await button("Сохранить настройки").click()
    await expect(cabinet).toContainText("Настройки организации сохранены · Версия 2")
    await field("Файл оформления").setInputFiles(file)
    await expect(field("Название для покупателей")).toHaveValue("Тихий берег")
    await expect(field("Разрешённые сайты")).toHaveValue("")
    const logo = await page.screenshot({ clip: { x: 10, y: 15, width: 32, height: 32 } })
    await field("Файл логотипа").setInputFiles({ name: "mark.png", mimeType: "image/png", buffer: logo })
    await expect(button("Убрать логотип")).toBeVisible()
    await button("Сохранить настройки").click()
    await expect(cabinet).toContainText("Настройки организации сохранены · Версия 3")
    const symbol = guest.locator(".brand img")
    let deliver!: () => void
    const blocked = new Promise<void>((resolve) => {
      deliver = resolve
    })
    await guest.route("**/api/v1/brand/**", async (route) => {
      await blocked
      await route.continue()
    })
    try {
      await guest.reload({ waitUntil: "domcontentloaded" })
      await expect(symbol).toHaveAttribute("src", /^\/api\/v1\/brand\/north\/[a-f0-9]{64}$/)
      await expect(symbol).toHaveJSProperty("naturalWidth", 0)
    } finally {
      deliver()
    }
    await expect(symbol).toHaveJSProperty("naturalWidth", 32)
    await fits(guest.locator("body"))
    expect(errors).toEqual([])
  } finally {
    await guest.close()
    await app.close()
  }
})

test("С нуля до публикации и первого расчёта без CSV и внешних подключений", async ({
  page,
  browser,
}, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  page.setDefaultTimeout(6800)
  const app = await server(false, true)
  const buyer = await browser.newPage()
  const errors: string[] = []
  page.on("pageerror", (e) => errors.push(e.message))
  try {
    await page.setViewportSize({ width: 1366, height: 900 })
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
    await expect(cabinet.getByText("Подготовьте каталог к показу")).toBeVisible()
    await expect(cabinet).toContainText("Готово 0 из 4 шагов")
    await page.mouse.move(0, 0)
    await page.screenshot({ path: report.outputPath("company-start.png"), animations: "disabled" })
    await cabinet.getByText("Квартиры и цены").click()
    for (const [name, value] of Object.entries({
      Город: "Казань",
      "Жилой комплекс": "Сосны",
      Корпус: "Корпус 1",
      "Цена квартиры, ₽": "9500000",
      Этаж: "7",
      "Комнат · 0 для студии": "1",
      "Код квартиры": "unit-1",
      "Тип плана": "studio",
    }))
      await cabinet.getByLabel(name, { exact: true }).fill(value)
    await button("Создать квартиру").click()
    await expect(cabinet).toContainText("Квартира unit-1 добавлена")
    await button("Планировки").click()
    await button("Изменить").click()
    await page.getByText("Ввести размеры вручную").click()
    const editor = page.getByRole("dialog", { name: /Размеры и контуры/ })
    await editor.getByRole("checkbox", { name: /Я проверил/ }).check()
    await editor.getByRole("button", { name: "Сохранить версию" }).click()
    await expect(cabinet).toContainText("На проверке")
    await button("Проверить").click()
    const publication = page.getByRole("dialog", { name: "Проверка перед публикацией" })
    await publication.getByRole("checkbox").first().waitFor()
    for (const box of await publication.getByRole("checkbox").all()) await box.check()
    await publication.getByRole("button", { name: "Опубликовать" }).click()
    await expect(cabinet).toContainText("Версия в каталоге")
    await button("Обзор").click()
    await expect(cabinet).toContainText("Готово 3 из 4 шагов")
    await buyer.goto(app.origin)
    await expect(buyer.locator(".studio h1")).toBeVisible()
    await expect(buyer.getByText(/Сосны/).first()).toBeVisible()
    await buyer.screenshot({ path: report.outputPath("first-unit.png") })
    expect(errors).toEqual([])
  } finally {
    await buyer.close()
    await app.close()
  }
})
