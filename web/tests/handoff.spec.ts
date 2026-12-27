import { test, expect, type Locator } from "@playwright/test"
import { server } from "./server"

async function activate(control: Locator, key = "Enter") {
  await expect(control).toBeEnabled()
  await control.press(key)
}

test("Администратор согласует и отзывает передачу с клавиатуры", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  try {
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    await activate(cabinet.getByRole("button", { name: "Настройки", exact: true }))
    await expect(cabinet.locator("fieldset").first()).toBeEnabled()
    await activate(cabinet.getByText("Передача каталога и приостановка доступа"))
    const panel = cabinet.getByRole("region", { name: "Обслуживание организации" })
    await expect(panel.getByText("Разрешений пока нет")).toBeVisible()
    const issue = panel.getByRole("button", { name: "Выдать разрешение" })
    const hash = panel.getByLabel("SHA-256 файла с открытым адресом age")
    await hash.fill("a".repeat(64))
    await expect(issue).toBeDisabled()
    await activate(panel.getByRole("checkbox"), "Space")
    await activate(issue)
    await expect(panel.getByText("Выгрузка · Действует")).toBeVisible()
    await activate(panel.getByRole("button", { name: "Отозвать разрешение" }))
    await expect(panel.getByText("Выгрузка · Отозвано")).toBeVisible()
    await panel.getByRole("combobox").selectOption("suspend")
    await expect(hash).toHaveCount(0)
    await expect(issue).toBeDisabled()
    await activate(panel.getByRole("checkbox"), "Space")
    await expect(async () => {
      await activate(panel.getByRole("button", { name: "Обновить разрешения" }))
      await expect(issue).toBeEnabled({ timeout: 1500 })
    }).toPass({ timeout: 12000 })
    await activate(issue)
    await expect(panel.getByText("Приостановка · Действует")).toBeVisible()
    await activate(panel.getByRole("button", { name: "Отозвать разрешение" }))
    await expect(panel.getByText("Приостановка · Отозвано")).toBeVisible()
    await expect(panel.getByRole("button", { name: "Отозвать разрешение" })).toHaveCount(0)
  } finally {
    await app.close()
  }
})

test("После отказа начальной загрузки кабинет разрешает обновление без потери входа", async ({
  page,
}) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  try {
    await page.route(
      "**/api/v1/admin/setup",
      (route) => route.fulfill({ status: 503, json: { detail: "Настройки временно недоступны" } }),
      { times: 1 },
    )
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const settings = cabinet.getByRole("button", { name: "Настройки", exact: true })
    await expect(cabinet.getByRole("alert")).toHaveText("Настройки временно недоступны")
    await expect(settings).toBeDisabled()
    await activate(cabinet.getByRole("button", { name: "Обновить кабинет" }))
    await activate(settings)
    await expect(cabinet.getByText("Передача каталога и приостановка доступа")).toBeVisible()
    await expect(cabinet.getByRole("alert")).toHaveCount(0)
  } finally {
    await app.close()
  }
})
