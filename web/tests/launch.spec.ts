import { test, expect } from "@playwright/test"
import { readFile } from "node:fs/promises"
import { server } from "./server"

test("Передача компании, сохранение проверки и обезличенная сводка", async ({ page }, report) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  const app = await server()
  const errors: string[] = []
  page.on("pageerror", (error) => errors.push(error.message))
  try {
    await page.setViewportSize({ width: 1420, height: 940 })
    await app.openAdmin(page)
    const cabinet = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => cabinet.getByRole("button", { name, exact: true })
    const field = (name: string) => cabinet.getByLabel(name, { exact: true })
    await button("Обзор").click()
    await button("Проверка запуска").click()
    await expect(button("Сохранить проверку")).toBeDisabled()
    await expect(field("Проверили доставку заявки")).toBeDisabled()
    for (const name of ["Эксплуатация", "Поддержка покупателей", "Остановка публикаций"]) {
      await expect(field(name)).toHaveValue("")
      await field(name).selectOption({ index: 1 })
    }
    await field("Сверили цены и наличие").check()
    await field("Определили порядок обмера").check()
    await expect(button("Скачать сводку")).toBeDisabled()
    page.once("dialog", (dialog) => dialog.dismiss())
    await button("Управлять сотрудниками").click()
    await expect(field("Сверили цены и наличие")).toBeChecked()
    await button("Сохранить проверку").click()
    await expect(cabinet).toContainText("Проверка сохранена · Версия 1")
    await button("Обзор").click()
    await button("Запуск").click()
    await expect(field("Сверили цены и наличие")).toBeChecked()
    await expect(field("Проверили восстановление")).not.toBeChecked()
    await expect(cabinet).toContainText("3 из 3")
    await expect(cabinet).toContainText("2 из 3")
    await expect(cabinet).toContainText("Демонстрационная среда")
    await page.mouse.move(0, 0)
    await page.screenshot({ path: report.outputPath("launch.png"), animations: "disabled" })
    const downloaded = page.waitForEvent("download")
    await button("Скачать сводку").click()
    const file = await downloaded
    expect(file.suggestedFilename()).toBe("Проверка-запуска.txt")
    const contents = await readFile(await file.path(), "utf-8")
    expect(contents).toContain("Сверили цены и наличие — выполнено")
    expect(contents).toContain("Демонстрационная среда")
    expect(contents).not.toContain("@")
    expect(contents).not.toContain(await field("Эксплуатация").inputValue())
    await page.setViewportSize({ width: 360, height: 780 })
    await expect(cabinet.locator(".launch-heading")).toBeVisible()
    await page.screenshot({ path: report.outputPath("launch-phone.png"), animations: "disabled" })
    expect(
      await cabinet.locator(".cabinet-content").evaluate((el) => el.scrollWidth - el.clientWidth),
    ).toBeLessThan(3)
    await field("Поддержка покупателей").selectOption({ index: 0 })
    await button("Сохранить проверку").click()
    await expect(cabinet).toContainText("Проверка сохранена · Версия 2")
    await button("Перейти к планировкам").click()
    await expect(cabinet.getByRole("searchbox")).toBeVisible()
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
