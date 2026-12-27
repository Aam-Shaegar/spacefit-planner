import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Возврат по письму без пустого проекта и с черновиком на устройстве", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  const email = "catalogue@example.com"
  const profile = page.getByRole("button", { name: email })
  const pass = page.getByRole("heading", { name: "Проход свободен" })
  const login = async (count: number) => {
    await page.getByRole("button", { name: "Войти", exact: true }).click()
    await page.getByLabel("Электронная почта").fill(email)
    await page.getByRole("button", { name: "Получить ссылку" }).click()
    await expect(page.getByText("Проверьте почту")).toBeVisible()
    await app.followEmail(page)
    await expect(profile).toBeVisible()
    await expect(page).toHaveURL(app.origin + "/")
    await page.getByRole("button", { name: "Мои проекты", exact: true }).first().click()
    await expect(page.getByRole("dialog").getByText("Владелец", { exact: true })).toHaveCount(count)
    await page.keyboard.press("Escape")
    await expect(page.getByRole("dialog")).toHaveCount(0)
  }
  try {
    await page.goto(app.origin)
    await expect(pass).toBeVisible({ timeout: 10000 })
    await login(1)
    await expect(pass).toBeVisible({ timeout: 10000 })
    await profile.click()
    await page.getByRole("button", { name: "Выйти", exact: true }).click()
    await expect(page.getByRole("button", { name: "Войти", exact: true })).toBeVisible()
    await expect(pass).toBeVisible({ timeout: 10000 })
    await page.getByRole("button", { name: "Закрепить расстановку" }).click()
    await page.locator(".item-row").filter({ hasText: "Диван" }).click()
    await page.getByLabel("Глубина", { exact: true }).fill("110")
    await page.getByRole("button", { name: "Применить", exact: true }).click()
    await expect(page.getByText("Параметры изменены")).toBeVisible()
    await login(2)
    await expect(page.getByText("Параметры изменены")).toBeVisible()
    await page.locator(".search-action button").click()
    await expect(page.locator(".studio .metrics")).toContainText("75 см", { timeout: 10000 })
  } finally {
    await app.close()
  }
})
