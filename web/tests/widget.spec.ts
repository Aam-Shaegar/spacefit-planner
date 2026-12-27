import { test, expect } from "@playwright/test"
import { createServer } from "node:http"
import { once } from "node:events"
import type { AddressInfo } from "node:net"
import { server } from "./server"

test("Виджет. Согласие и просмотр без доступа к сессии партнёра", async ({ page }, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  const site = createServer((_req, res) => {
    res.setHeader("Content-Type", "text/html; charset=utf-8")
    res.end(
      '<!doctype html><html lang="ru"><body><script>window.events=[]; for (const kind of ["ready","selected","submitted"]) document.addEventListener("spacefit:"+kind, event=>events.push([event.type,event.detail]))</script><script data-org="north" data-complex="birch" src="' +
        app.origin +
        '/embed.js"></script></body></html>',
    )
  })
  site.listen(0, "127.0.0.1")
  await once(site, "listening")
  const origin = "http://localhost:" + (site.address() as AddressInfo).port
  const guest = await page.context().newPage()
  const errors: string[] = []
  guest.on("pageerror", (error) => errors.push(error.message))
  try {
    await app.openAdmin(page)
    const admin = page.getByRole("dialog", { name: /^Кабинет/ })
    await admin.getByText("Настройки", { exact: true }).click()
    await admin.getByLabel("Разрешённые сайты").fill(origin)
    await admin.getByRole("combobox", { name: "CRM", exact: true }).selectOption("sales")
    await admin.getByRole("button", { name: "Сохранить настройки" }).click()
    await expect(admin).toContainText("Настройки организации сохранены")
    await admin.getByText("Виджет", { exact: true }).click()
    await expect(admin.getByLabel("Код виджета")).toHaveValue(/embed.js/)
    await guest.setViewportSize({ width: 1420, height: 875 })
    await guest.goto(origin)
    const widget = guest.frameLocator("iframe")
    const events = () => guest.evaluate(() => Reflect.get(window, "events"))
    await expect(widget.getByText("Проход свободен", { exact: true })).toBeVisible({ timeout: 8000 })
    await expect(widget.getByText("Мои проекты")).toHaveCount(0)
    await expect(widget.getByText("Загрузить план")).toHaveCount(0)
    await expect(widget.getByRole("button", { name: "Кабинет" })).toHaveCount(0)
    await guest.evaluate(() =>
      window.postMessage({ type: "spacefit:submitted", version: 1 }, location.origin),
    )
    await guest.screenshot({ path: report.outputPath("widget.png") })
    await widget.getByText("Смотреть квартиры").click()
    await widget.getByRole("button", { name: "Выбрать квартиру" }).first().click()
    await widget.getByLabel("Электронная почта").fill("buyer@example.com")
    await widget.getByText("Получить код для записи").click()
    await expect(widget.getByLabel("Код из письма")).toBeVisible()
    await widget.getByLabel("Код из письма").fill(await app.contact())
    await widget.getByRole("button", { name: "Подтвердить адрес" }).click()
    const submit = widget.getByText("Отправить заявку")
    await expect(submit).toBeDisabled()
    await widget.getByRole("checkbox", { name: /Согласен на передачу/ }).check()
    await guest.screenshot({ path: report.outputPath("consent.png") })
    await submit.click()
    await expect(widget.getByText("Запрос отправлен")).toBeVisible()
    expect(await events()).toEqual([
      ["spacefit:ready", { version: 1 }],
      ["spacefit:selected", { version: 1, unitId: "a12" }],
      ["spacefit:submitted", { version: 1 }],
    ])
    await admin.getByText("Продажи", { exact: true }).click()
    await expect(admin).toContainText("buyer@example.com")
    await expect(async () => {
      await admin.getByText("Обновить заявки").click()
      await expect(admin).toContainText("Доставлено", { timeout: 500 })
    }).toPass({ timeout: 6500 })
    await admin.getByText("Схема", { exact: true }).click()
    const scheme = page.getByRole("dialog", { name: /Переданная схема/ })
    await expect(scheme).toContainText("p17-4")
    await scheme.getByRole("button", { name: "Закрыть", exact: true }).click()
    await admin.getByText("Встреча", { exact: true }).click()
    const meeting = page.getByRole("dialog", { name: /Встреча ·/ })
    await meeting.getByRole("combobox").selectOption("confirmed")
    await meeting.getByLabel("Проверил наличие", { exact: false }).check()
    await meeting.getByText("Сохранить итог").click()
    await expect(admin).toContainText("Встреча подтверждена")
    await guest.setViewportSize({ width: 390, height: 850 })
    await widget.getByText("Понятно").click()
    await widget.getByRole("button", { name: "Мои просмотры", exact: true }).click()
    await expect(widget.getByRole("dialog")).toContainText("Встреча подтверждена")
    await admin.getByText("Виджет", { exact: true }).click()
    await admin.getByRole("combobox", { name: "Жилой комплекс", exact: true }).selectOption("birch")
    await admin.getByLabel(/Проверил запись/).check()
    await admin.getByText("Начать набор").click()
    await expect(admin).toContainText("Набор участников начат")
    await guest.reload()
    await expect.poll(events).toHaveLength(1)
    await admin.getByText("Обновить отчёт").click()
    await expect(admin.locator("tbody tr td:first-of-type", { hasText: "1" })).toHaveCount(1)
    await admin.getByLabel(/Дополнительные расходы/).fill("1240.87")
    await admin.getByLabel(/Цена просмотра/).fill("740")
    await admin.getByText("Сохранить расходы").click()
    await expect(admin).toContainText("Расходы пилота сохранены")
    await page.screenshot({ path: report.outputPath("pilot.png") })
    page.once("dialog", async (dialog) => {
      await dialog.accept()
    })
    await admin.getByText("Остановить набор").click()
    await expect(admin).toContainText("Набор остановлен")
    expect(errors).toEqual([])
  } finally {
    await guest.close()
    site.close()
    await app.close()
  }
})
