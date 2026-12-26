import { expect, test } from "@playwright/test"

const origin = process.env.SPACEFIT_ORIGIN || "http://127.0.0.1:51880"
for (const [name, width, height] of [
  ["desktop", 1440, 920],
  ["phone", 390, 844],
] as const) {
  test(name + " SF-01 → SF-02, восстановление и сравнение", async ({ page }, caseInfo) => {
    await page.setViewportSize({ width, height })
    const errors: string[] = []
    page.on("pageerror", (error) => errors.push(error.message))
    await page.goto(origin)
    await expect(page.getByRole("heading", { name: "Проход свободен" })).toBeVisible({ timeout: 12000 })
    const main = page.locator(".studio")
    await expect(main.locator(".metrics")).toContainText("90 см")
    await expect(main.locator(".metrics")).toContainText("95 см")
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: caseInfo.outputPath(name + ".png") })
    const mobile = name === "phone"
    if (mobile) await page.getByRole("button", { name: "Мебель", exact: true }).click()
    await page.getByRole("button", { name: "Закрепить расстановку" }).click()
    await page.locator(".item-row").filter({ hasText: "Диван" }).click()
    await page.getByLabel("Глубина", { exact: true }).fill("110")
    await page.getByRole("button", { name: "Применить", exact: true }).click()
    await page.reload()
    await expect(page.getByText("Параметры изменены")).toBeVisible()
    if (mobile) await page.getByRole("button", { name: "Мебель", exact: true }).click()
    await page.locator(".search-action button").click()
    await expect(main.getByRole("heading", { name: "Нужен замер" })).toBeVisible({ timeout: 12000 })
    await expect(main.locator(".metrics")).toContainText("75 см")
    await expect(main.locator(".metrics")).toContainText("80 см")
    await expect(main.locator(".clearance")).toContainText("Измерьте просвет")
    await page.screenshot({ path: caseInfo.outputPath(name + "-gap.png") })
    await page.getByRole("button", { name: "Сравнить версии" }).click()
    const compare = page.getByRole("dialog")
    await expect(compare).toContainText("90 см")
    await expect(compare).toContainText("75 см")
    await expect(page.locator("body")).toHaveJSProperty("scrollWidth", width)
    expect(errors).toEqual([])
  })
}
