import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Приглашение менеджера, подключение на телефоне и отзыв роли", async ({
  page,
  browser,
}, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server(false, true)
  const next = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true })
  const email = "sales@example.org"
  page.setDefaultTimeout(5800)
  next.setDefaultTimeout(5800)
  const errors: string[] = []
  for (const window of [page, next]) window.on("pageerror", (error) => errors.push(error.message))
  const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
  const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
  try {
    await page.setViewportSize({ width: 1420, height: 940 })
    await app.openAdmin(page)
    await button("Сотрудники").click()
    await cabinet.getByLabel("Рабочая почта").fill(email)
    await cabinet.getByRole("combobox", { name: "Роль" }).selectOption("sales")
    await button("Создать приглашение").click()
    const token = await cabinet.getByLabel("Код для сотрудника").inputValue()
    expect(token.length).toBe(32)
    await button("Закрыть код").click()
    await expect(cabinet.getByText("Ожидают входа · 1")).toBeVisible()
    await next.goto(app.origin)
    await next.getByRole("button", { name: "Войти", exact: true }).click()
    await next.getByLabel("Электронная почта").fill(email)
    await next.getByRole("button", { name: "Получить ссылку" }).click()
    await expect(next.getByText("Проверьте почту")).toBeVisible()
    await app.followEmail(next)
    const account = next.getByRole("dialog", { name: "Мой профиль" })
    await expect(account.getByLabel("Код приглашения")).toBeVisible()
    await next.screenshot({ path: report.outputPath("team-mobile.png"), animations: "disabled" })
    await account.getByLabel("Код приглашения").fill(token)
    await account.getByRole("button", { name: "Подключить приложение" }).click()
    const stamp = account.getByRole("img", { name: /QR-код/ })
    await expect(stamp).toBeVisible()
    for (const width of [390, 320, 844, 390]) {
      await next.setViewportSize({ width, height: width === 844 ? 390 : 844 })
      await expect
        .poll(() =>
          stamp.evaluate((img: HTMLImageElement) => {
            const pitch = img.naturalWidth / 6
            return (
              pitch > 0 &&
              img.clientWidth % pitch === 0 &&
              img.clientWidth <= img.parentElement!.clientWidth &&
              img.clientHeight === img.clientWidth &&
              img.clientWidth >= pitch * 3
            )
          }),
        )
        .toBe(true)
    }
    await account.getByText("Ввести ключ вручную").click()
    expect(await account.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThan(
      3,
    )
    const key = await account.getByLabel("Ключ приложения").inputValue()
    await account.getByLabel("Код из приложения").fill(await app.factor(key))
    await account.getByRole("button", { name: "Войти в кабинет" }).click()
    await expect(next.getByRole("dialog", { name: "Просмотры и продажи" })).toBeVisible()
    await expect(next.getByRole("button", { name: "Настройки", exact: true })).toHaveCount(0)
    await button("Обновить кабинет").click()
    await expect(cabinet.getByText("Команда · 2")).toBeVisible()
    await expect(cabinet.getByText("Ожидают входа · 0")).toBeVisible()
    await page.mouse.move(0, 0)
    await page.screenshot({ path: report.outputPath("team.png"), animations: "disabled" })
    await button("Изменить").click()
    await cabinet.getByRole("combobox", { name: "Роль" }).selectOption("")
    page.once("dialog", (d) => d.accept())
    await button("Отозвать доступ").click()
    await expect(cabinet.getByText("Команда · 1")).toBeVisible()
    await next.reload()
    await expect(next.getByRole("button", { name: email })).toBeVisible()
    await expect(next.getByRole("button", { name: "Кабинет", exact: true })).toHaveCount(0)
    expect(errors).toEqual([])
  } finally {
    await next.close()
    await app.close()
  }
})

test("Истечение доступа при сохранении не удаляет черновик настроек", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  page.setDefaultTimeout(5800)
  const app = await server(false, true)
  try {
    await app.openAdmin(page)
    await page.getByRole("button", { name: "Настройки", exact: true }).click()
    const brand = page.getByLabel("Название для покупателей")
    await brand.fill("Тихий берег")
    await app.expire()
    const save = page.getByRole("button", { name: "Сохранить настройки" })
    await save.click()
    await expect(page.getByRole("dialog", { name: "Подтвердите доступ" })).toBeVisible()
    await expect(brand).toBeHidden()
    await app.renew(page)
    await expect(brand).toBeVisible()
    await expect(brand).toHaveValue("Тихий берег")
    await save.click()
    await expect(page.getByText("Настройки организации сохранены · Версия 1")).toBeVisible()
  } finally {
    await app.close()
  }
})
