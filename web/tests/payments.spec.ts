import { test, expect } from "@playwright/test"
import { reloadBeforeProgress, server } from "./server"

test("Пакет сравнений. Платёж, двойная квитанция и однократное списание", async ({ page }, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  page.setDefaultTimeout(4500)
  const app = await server()
  const errors: string[] = []
  page.on("pageerror", (error) => errors.push(error.message))
  try {
    await page.setViewportSize({ width: 1410, height: 910 })
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const close = () => page.getByRole("button", { name: "Закрыть", exact: true }).click()
    await cabinet.getByText("Настройки", { exact: true }).click()
    await cabinet.getByRole("combobox", { name: "Оплата", exact: true }).selectOption("store")
    await cabinet.getByText("Сохранить настройки").click()
    await expect(cabinet).toContainText("Настройки организации сохранены")
    await cabinet.getByText("Виджет", { exact: true }).click()
    await cabinet.getByRole("combobox", { name: "Жилой комплекс" }).selectOption("river")
    page.once("dialog", async (d) => {
      await d.accept()
    })
    await cabinet.getByText("Остановить показ ЖК").click()
    await expect(cabinet).toContainText("Показ комплекса остановлен")
    await cabinet.getByText("Расходы", { exact: true }).click()
    await expect(cabinet).toContainText("1 ЖК ×")
    for (const label of [
      "Вычисления",
      "Хранение",
      "Ручная проверка",
      "Поддержка",
      "Поступления от застройщика",
    ])
      await cabinet.getByLabel(label, { exact: false }).fill(label.startsWith("Пост") ? "11000" : "2200")
    await cabinet.getByLabel(/Сверил состав/).check()
    await cabinet.getByText("Зафиксировать отчёт").click()
    await expect(cabinet).toContainText("Отчёт зафиксирован")
    await page.screenshot({ path: report.outputPath("costs.png") })
    await close()
    await app.arrange("plan")
    const profile = page.getByRole("dialog", { name: "Мой профиль" })
    const account = () => page.getByRole("button", { name: "catalogue@example.com" }).click()
    await account()
    const purchase = profile.getByText(/Перейти к оплате/)
    await expect(purchase).toBeDisabled()
    await profile.getByRole("checkbox").check()
    await purchase.click()
    await expect(page.getByText("Учебная касса")).toBeVisible()
    await app.arrange("paid")
    await page.getByRole("link", { name: "Вернуться" }).click()
    await expect(profile).toContainText("Оплата подтверждена")
    await expect(profile).toContainText("Сравнения файлов · 1")
    await page.screenshot({ path: report.outputPath("balance.png") })
    await close()
    await page.getByText("Мои проекты", { exact: true }).first().click()
    const projects = page.getByRole("dialog", { name: "Мои проекты" })
    await projects.getByText("Планы", { exact: true }).click()
    await projects.getByLabel(/Комната из PDF/).check()
    await projects.getByText("Сравнить выбранные").click()
    const submitted = await reloadBeforeProgress(page, () =>
      page.getByText("Использовать сравнение").click(),
    )
    await expect(page.locator(".studio h1")).toHaveText("Комната из PDF")
    await expect(page.locator(".metrics")).toContainText("90 см")
    await account()
    await expect(profile).toContainText("Сравнения файлов · 0")
    await profile.getByText("Операции с пакетом").click()
    await expect(profile).toContainText("Сравнение планов")
    await expect(profile).toContainText("Покупка пакета")
    expect(submitted).toEqual(["/api/v1/searches"])
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
