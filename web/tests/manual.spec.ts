import { test, expect } from "@playwright/test"
import { server } from "./server"

test("Без подключения модели скан доступен для ручного обмера", async ({ page }, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server("storage")
  page.setDefaultTimeout(5800)
  try {
    await page.setViewportSize({ width: 1320, height: 875 })
    await page.goto(app.origin)
    await page.getByText("Загрузить план").click()
    const modal = page.getByRole("dialog")
    await expect(modal.getByText(/Чертёж откроется для ручного обмера/)).toBeVisible()
    await modal
      .locator('input[type="file"]')
      .setInputFiles({ name: "room.png", mimeType: "image/png", buffer: await app.drawing("shadow") })
    await expect(modal.getByRole("button", { name: "Распознать план" })).toHaveCount(0)
    await expect(modal.getByText("Повернуть на 90°")).toBeVisible()
    await expect(modal.getByText(/Автоматическое распознавание не подключено/)).toBeVisible()
    await modal.getByRole("button", { name: "Ввести размеры вручную" }).click()
    await expect(page.getByRole("dialog", { name: "Размеры и контуры" })).toBeVisible()
    await expect(modal.locator(".asset-preview img")).toBeVisible()
    await expect(modal.getByText("Размеры в полях взяты из примера.")).toBeVisible()
    await modal.getByLabel("Длина комнаты").fill("370")
    await modal.getByLabel("Я проверил").check()
    await modal.getByLabel("Ширина комнаты").fill("520")
    await expect(modal.getByText("Сохранить и проверить")).toBeDisabled()
    await page.screenshot({ path: report.outputPath("manual.png"), animations: "disabled" })
  } finally {
    await app.close()
  }
})

test("Пустой каталог предлагает личный план без сброса несуществующих фильтров", async ({ page }) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server(false, true)
  try {
    await page.setViewportSize({ width: 1366, height: 880 })
    await page.goto(app.origin)
    await expect(page.getByRole("heading", { name: "Проверьте свой план" })).toBeVisible()
    await expect(page.getByText("Свободных квартир пока нет")).toBeVisible()
    await expect(page.getByText("Сбросить фильтры")).toHaveCount(0)
    await expect(page.getByLabel("Сортировка")).toHaveCount(0)
    await expect(page.getByText("SpaceFit")).toHaveCount(0)
    await page.getByText("Загрузить план").click()
    await expect(page.getByRole("dialog", { name: "Добавить план" })).toBeVisible()
    await page.keyboard.press("Escape")
    await page.setViewportSize({ width: 360, height: 740 })
    await page.getByRole("button", { name: "Ввести размеры вручную" }).click()
    await expect(page.getByRole("dialog", { name: "Размеры и контуры" })).toBeVisible()
    await expect(page.getByRole("button", { name: "Сохранить и проверить" })).toBeDisabled()
    await page.keyboard.press("Escape")
    await page.getByRole("button", { name: /^Варианты/ }).click()
    await expect(page.getByText("Свободных квартир пока нет")).toBeVisible()
    await expect(page.getByText("Сбросить фильтры")).toHaveCount(0)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth))
      .toBe(0)
  } finally {
    await app.close()
  }
})
