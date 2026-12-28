import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Один браузер, два сайта компаний и независимые права на кабинет", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const first = await server()
  try {
    const second = await server(false, true)
    try {
      const other = await page.context().newPage()
      page.setDefaultTimeout(7500)
      other.setDefaultTimeout(7500)
      await first.openAdmin(page)
      await expect(page.getByRole("dialog", { name: "Кабинет · Северный квартал" })).toBeVisible()
      await other.goto(second.origin)
      await expect(other.getByRole("link", { name: /Новый каталог/ })).toBeVisible()
      const current = async (origin: string) => page.request.get(origin + "/api/v1/admin/setup")
      expect((await current(second.origin)).status()).toBe(403)
      expect((await current(first.origin)).status()).toBe(200)
      await second.openAdmin(other)
      await expect(other.getByRole("dialog", { name: "Кабинет · Новый каталог" })).toBeVisible()
      const read = async (origin: string) =>
        (await (await current(origin)).json()).profile.organization.name
      expect(await read(second.origin)).toBe("Новый каталог")
      expect(await read(first.origin)).toBe("Северный квартал")
      await page.getByRole("button", { name: "Обновить кабинет" }).click()
      await expect(page.getByRole("button", { name: "Настройки", exact: true })).toBeEnabled()
      const logged = await other.request.delete(second.origin + "/api/v1/session", {
        headers: { Origin: second.origin },
      })
      expect(logged.ok()).toBeTruthy()
      expect((await current(second.origin)).ok()).toBeFalsy()
      expect(await read(first.origin)).toBe("Северный квартал")
    } finally {
      await second.close()
    }
  } finally {
    await first.close()
  }
})
