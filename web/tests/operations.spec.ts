import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Остановка публикации, подтверждение и отказ гостю", async ({ page, browser }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  const guest = await browser.newPage()
  try {
    await guest.goto(app.origin)
    await expect(guest.getByText("Проход свободен")).toBeVisible()
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
    await button("Снять с публикации").click()
    await page.getByRole("button", { name: "Отмена" }).click()
    await expect(button("Снять с публикации")).toBeVisible()
    await button("Снять с публикации").click()
    await page.getByRole("button", { name: "Снять и пересчитать" }).click()
    await expect(cabinet.getByText("Снят с публикации", { exact: true })).toBeVisible()
    await expect(button("Проверить")).toHaveCount(0)
    await guest.reload()
    await expect(guest.getByText("Версия устарела", { exact: true })).toBeVisible()
    await button("Модели").click()
    await expect(cabinet.getByText("Не подключено", { exact: true })).toBeVisible()
    await expect(button("Начать сравнение на копиях")).toHaveCount(0)
    expect((await guest.request.get(app.origin + "/api/v1/admin/models")).status()).toBe(403)
  } finally {
    await guest.close()
    await app.close()
  }
})

test("Две модели, копия, 5%, откат, новое распознавание в редакторе", async ({ page }, report) => {
  test.skip(!process.env.SPACEFIT_BROWSER_BUCKET, "Нужны два комплекта весов и тестовый бакет")
  test.setTimeout(80000)
  const app = await server(true)
  const errors: string[] = []
  page.on("pageerror", (error) => errors.push(error.message))
  page.setDefaultTimeout(7500)
  try {
    await page.setViewportSize({ width: 1366, height: 900 })
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
    await button("Модели").click()
    await button("Начать сравнение на копиях").click()
    await expect(cabinet.getByRole("heading", { name: "Сравнение на копиях" })).toBeVisible()
    const headers = { "X-Project-Id": "catalog", "Content-Type": "image/png" }
    const asset = await page.request.post(app.origin + "/api/v1/assets", {
      data: await app.drawing("shadow"),
      headers,
    })
    expect(asset.ok()).toBeTruthy()
    const job = await page.request.post(app.origin + "/api/v1/extractions", {
      data: { assetId: (await asset.json()).id, page: 0 },
      headers: { "X-Project-Id": "catalog" },
    })
    expect(job.ok()).toBeTruthy()
    await expect
      .poll(
        async () =>
          (await (await page.request.get(app.origin + "/api/v1/admin/models")).json()).pairs[0]?.pairs,
        { timeout: 15000 },
      )
      .toBe(1)
    await button("Обновить сравнение").click()
    await cabinet.getByLabel("Включить Сканы").check()
    await button("Перейти к 5% загрузок").click()
    await button("Подтвердить смену").click()
    await expect(cabinet.getByRole("heading", { name: "Проверка на 5% загрузок" })).toBeVisible()
    await page.screenshot({ path: report.outputPath("canary.png") })
    await button("Планировки").click()
    await button("Заменить").click()
    const wizard = page.getByRole("dialog", { name: /^(Добавить план|Размеры и контуры)/ })
    await wizard
      .locator("input[type=file]")
      .setInputFiles({ name: "room.png", mimeType: "image/png", buffer: await app.drawing("canary") })
    await wizard.getByRole("button", { name: "Распознать план" }).click()
    async function calibrate(version: string) {
      await expect(wizard.getByText(new RegExp("Скан · " + version))).toBeVisible({ timeout: 15000 })
      for (const [label, unit] of [
        ["3,4", "m"],
        ["4500", "mm"],
      ]) {
        const row = wizard.locator(".inset").filter({ hasText: "Подпись «" + label + "»" })
        await row.getByLabel("Отрезок").selectOption({ index: 1 })
        await row.getByLabel("Единица измерения").selectOption(unit)
      }
      await wizard.getByRole("button", { name: "Проверить масштаб" }).click()
      await wizard.getByText("Проверить контуры и двери").click()
      await wizard.getByLabel("Я проверил").check()
      await wizard.getByRole("button", { name: "Сохранить версию" }).click()
      await expect(cabinet).toContainText("На проверке")
    }
    await calibrate("sf-vision-1.1")
    await button("Проверить").click()
    const publication = page.getByRole("dialog", { name: "Проверка перед публикацией" })
    await publication.getByRole("checkbox").first().waitFor()
    for (const input of await publication.getByRole("checkbox").all()) await input.check()
    await publication.getByRole("button", { name: "Опубликовать" }).click()
    await expect(cabinet).toContainText("Версия в каталоге")
    await button("Модели").click()
    await button("Вернуть основную версию").click()
    await button("Подтвердить смену").click()
    await expect(cabinet).toContainText("повторных проверок 1")
    await expect(cabinet).toContainText("скрыто публикаций 1")
    await page.setViewportSize({ width: 390, height: 844 })
    expect(await cabinet.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThan(3)
    await page.setViewportSize({ width: 1366, height: 900 })
    await button("Планировки").click()
    await button("Изменить").click()
    await wizard.getByRole("button", { name: "Открыть новое распознавание" }).click()
    await calibrate("sf-vision-1.0")
    await button("Состояние").click()
    await expect(cabinet.getByText("Состояние сервисов", { exact: false })).toBeVisible()
    await expect(cabinet.getByText("Повтор", { exact: true })).toBeVisible()
    await page.screenshot({ path: report.outputPath("monitor.png") })
    await page.setViewportSize({ width: 390, height: 844 })
    expect(await cabinet.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThan(3)
    await button("Планировки").click()
    await expect(button("Снять с публикации")).toHaveCount(0)
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
