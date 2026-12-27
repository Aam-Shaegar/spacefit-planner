import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Администратор согласует и отзывает передачу с клавиатуры", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  try {
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    await cabinet.getByRole("button", { name: "Настройки", exact: true }).press("Enter")
    await cabinet.getByText("Передача каталога и приостановка доступа").press("Enter")
    const panel = cabinet.getByRole("region", { name: "Обслуживание организации" })
    await expect(panel.getByText("Разрешений пока нет")).toBeVisible()
    const issue = panel.getByRole("button", { name: "Выдать разрешение" })
    const hash = panel.getByLabel("SHA-256 файла с открытым адресом age")
    await hash.fill("a".repeat(64))
    await expect(issue).toBeDisabled()
    await panel.getByRole("checkbox").press("Space")
    await issue.press("Enter")
    await expect(panel.getByText("Выгрузка · Действует")).toBeVisible()
    await panel.getByRole("button", { name: "Отозвать разрешение" }).press("Enter")
    await expect(panel.getByText("Выгрузка · Отозвано")).toBeVisible()
    await panel.getByRole("combobox").selectOption("suspend")
    await expect(hash).toHaveCount(0)
    await expect(issue).toBeDisabled()
    await panel.getByRole("checkbox").press("Space")
    await panel.getByRole("button", { name: "Обновить разрешения" }).press("Enter")
    await expect(issue).toBeEnabled()
    await issue.press("Enter")
    await expect(panel.getByText("Приостановка · Действует")).toBeVisible()
    await panel.getByRole("button", { name: "Отозвать разрешение" }).press("Enter")
    await expect(panel.getByText("Приостановка · Отозвано")).toBeVisible()
    await expect(panel.getByRole("button", { name: "Отозвать разрешение" })).toHaveCount(0)
  } finally {
    await app.close()
  }
})
