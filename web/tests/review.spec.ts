import { expect, test } from "@playwright/test"
import { createServer } from "vite"

test("SF-04. У неоднозначной подписи обязательны отрезок и единица", async ({ page }) => {
  const vite = await createServer({
    server: { host: "127.0.0.1", port: 0, hmr: false },
    logLevel: "error",
  })
  try {
    await vite.listen()
    await page.goto(vite.resolvedUrls!.local[0] + "tests/review.html")
    await expect(page.getByText("Подпись «3,4»")).toBeVisible()
    await expect(page.locator("line[data-candidate]")).toHaveCount(2)
    const accept = page.getByRole("button", { name: "Принять привязку" })
    await expect(accept).toBeDisabled()
    await page.getByLabel("Отрезок").selectOption("B")
    await expect(accept).toBeDisabled()
    await page.getByLabel("Единица измерения").selectOption("m")
    await expect(accept).toBeEnabled()
    await page.getByLabel("Отрезок").selectOption("")
    await expect(accept).toBeDisabled()
  } finally {
    await vite.close()
  }
})
