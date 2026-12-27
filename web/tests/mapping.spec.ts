import { test, expect } from "@playwright/test"
import { readFile } from "node:fs/promises"
import { server } from "./server"

const file =
  'Код ЖК;ЖК;Город;Код корпуса;Корпус;Лот;План;Комнат;Этаж;Стоимость;Статус;Дата обновления;Ответственный\ngrove;"Роща; у реки";Казань;r1;Дом 1;L001;park1;студия;5;6 100 000,00 ₽;Свободна;18.01.2026 10:30 +03:00;Локальная заметка\ngrove;"Роща; у реки";Казань;r1;Дом 1;L002;park1;студия;8;6 890 000;Бронь;18.01.2026 11:15 +03:00;Локальная заметка'

test("Настройка выгрузки без отправки посторонних полей и перенос схемы на новый файл", async ({
  page,
}, info) => {
  test.skip(!process.env.SPACEFIT_TEST_DSN, "Требуется PostgreSQL")
  page.setDefaultTimeout(5200)
  const app = await server(false, true)
  const sent: string[] = []
  const errors: string[] = []
  page.on("pageerror", (error) => errors.push(error.message))
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/admin/imports"))
      sent.push(request.postDataJSON().csv)
  })
  try {
    await page.setViewportSize({ width: 1400, height: 940 })
    await app.openAdmin(page)
    const panel = page.getByRole("dialog", { name: /^Кабинет/ })
    const button = (name: string) => panel.getByRole("button", { name, exact: true })
    const field = (name: string) => panel.getByLabel(name, { exact: true })
    const upload = (text: string) =>
      field("Файл квартир CSV").setInputFiles({
        name: "Выгрузка.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(text),
      })
    await button("Импорт").click()
    await upload(file)
    await expect(panel.getByText("Сопоставление столбцов", { exact: true })).toBeVisible()
    await expect(button("Проверить CSV")).toBeDisabled()
    await field("Столбец · Код планировки").selectOption({ label: "План" })
    await field("Столбец · Источник").selectOption("constant")
    await field("Значение · Источник").fill("local")
    await expect(button("Проверить CSV")).toBeEnabled()
    await expect(panel).not.toContainText("Локальная заметка")
    expect(sent).toEqual([])
    await panel.locator(".csv-map").evaluate((el) => el.scrollIntoView({ block: "start" }))
    await page.screenshot({ path: info.outputPath("import-mapping.png"), animations: "disabled" })
    const download = page.waitForEvent("download")
    await button("Скачать схему").click()
    const scheme = await readFile(await (await download).path(), "utf8")
    for (const data of ["Локальная заметка", "6 100 000", "Казань", "Ответственный", "L001", "local"])
      expect(scheme).not.toContain(data)
    await button("Проверить CSV").click()
    await expect(panel).toContainText("Предпросмотр · принято 2")
    expect(sent).toHaveLength(1)
    expect(sent[0]).toContain("6100000")
    expect(sent[0]).toContain("reserved")
    expect(sent[0]).not.toContain("Локальная заметка")
    await field("Значение · Источник").fill("new")
    await expect(button("Импортировать строки · 2")).toHaveCount(0)
    await expect(panel).not.toContainText("Проверьте строки перед импортом")
    await upload(
      file
        .split("\n")
        .map((row) => "Номер;" + row)
        .join("\n"),
    )
    await field("Загрузить схему").setInputFiles({
      name: "columns.json",
      mimeType: "application/json",
      buffer: Buffer.from(scheme),
    })
    await expect(field("Столбец · Код планировки").locator("option:checked")).toHaveText("План")
    await field("Значение · Источник").fill("local")
    await page.setViewportSize({ width: 390, height: 844 })
    await expect
      .poll(() =>
        button("Импорт").evaluate((el) => {
          const menu = el.closest("nav")!.getBoundingClientRect()
          const box = el.getBoundingClientRect()
          return box.left >= menu.left && box.right <= menu.right
        }),
      )
      .toBe(true)
    await panel.locator(".csv-map").evaluate((el) => el.scrollIntoView({ block: "start" }))
    expect(
      await panel.locator(".cabinet-content").evaluate((el) => el.scrollWidth - el.clientWidth),
    ).toBeLessThan(3)
    await page.screenshot({ path: info.outputPath("import-mobile.png"), animations: "disabled" })
    await button("Проверить CSV").click()
    await expect(panel).toContainText("Предпросмотр · принято 2")
    expect(sent[0]).toEqual(sent[1])
    await button("Импортировать строки · 2").click()
    await expect(panel).toContainText("Применено 2")
    await button("Квартиры").click()
    await expect(button("Изменить L001")).toBeVisible()
    expect(errors).toEqual([])
  } finally {
    await app.close()
  }
})
