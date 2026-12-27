import { test, expect } from "@playwright/test"
import { readFileSync } from "node:fs"
import {
  asText,
  checkMapping,
  constant,
  convert,
  heading,
  issueReport,
  readSheet,
  restoreScheme,
  saveScheme,
  stage,
  suggest,
  unassigned,
  unmapped,
} from "../src/stockFile"

const read = (text: string) => readSheet(new TextEncoder().encode(text).buffer)
const canonical = readFileSync("../examples/stock.csv", "utf-8").trim()

test("Образец и формат обмена не расходятся", () => {
  const sheet = read("\ufeff" + canonical)
  expect(sheet.header.join(",")).toBe(heading)
  const map = suggest(sheet)
  expect(checkMapping(sheet, map).size).toBe(0)
  expect(convert(sheet, map, new Map())).toBe(canonical)
  expect(restoreScheme(sheet, saveScheme(sheet, map))).toEqual(map)
})

test("Разделитель, кавычки и переносы строк в дополнительном поле", () => {
  const sheet = read(
    'sep=;\r\nИсточник;"Код; ЖК";Описание\r\nsimple;"дом ""на воде""";"верх\r\nниз"\r\n',
  )
  expect(sheet.separator).toBe(";")
  expect(sheet.rows).toEqual([["simple", 'дом "на воде"', "верх\r\nниз"]])
  expect(read('Код\t"Поле, с запятой"\n001\tА').rows[0][0]).toBe("001")
  const legacy = readSheet(new Uint8Array([0xc4, 0xee, 0xec, 59, 65, 10, 49, 59, 50]).buffer)
  expect(legacy.header[0]).toBe("Дом")
  expect(legacy.encoding).toBe("Windows-1251")
  const wide = readSheet(new Uint8Array(Buffer.from("\ufeffДом;Код\r\nА;001", "utf16le")).buffer)
  expect(wide.rows[0]).toEqual(["А", "001"])
})

test("Синтаксис, двусмысленные столбцы и ограничения размера", () => {
  for (const bad of [
    "a,b",
    "x, x \n1,2",
    ",b\n1,2",
    "a;b\n1;2;3",
    'a,b\n"1,2',
    'a,b\n"1"x,2',
    'a,b\nx"y,2',
    "a,b\n0,\u0000",
    "a,b\n" + "x,y\n".repeat(2001),
    "a,b\n1," + "2".repeat(8200),
  ]) {
    expect(() => read(bad)).toThrow()
  }
  expect(() => readSheet(new ArrayBuffer(2000001))).toThrow()
  expect(read("a,b\n" + "x,y\n".repeat(2000)).rows).toHaveLength(2000)
  expect(suggest(read("Код ЖК;ID ЖК\ncode,id;123")).complex_id.column).toBe(unassigned)
})

test("Цены и статусы требуют явных значений, время содержит смещение", () => {
  const format = (value: string, field: Parameters<typeof asText>[1]) => asText(value, field, new Map())
  for (const price of ["6\u00a0100\u00a0000,00 ₽", "6 100 000 руб.", "6100000.0"])
    expect(format(price, "price")).toBe("6100000")
  for (const price of ["6100000,70", "6.1", "1 23 456", "2e3", "=123", "-1", "6,100,000"])
    expect(format(price, "price")).toBe("")
  expect(format("студия", "rooms")).toBe("0")
  expect(format("11.02.2026 10:00 +03:00", "event_at")).toBe("2026-02-11T10:00+03:00")
  for (const value of ["11.02.2026 10:00", "2026-02-11T10:00", "40433", ""])
    expect(format(value, "event_at")).toBe("")
  expect(stage("Забронирована")).toBe("reserved")
  expect(stage("не свободна")).toBeUndefined()
  const sheet = read(canonical.replace("available", "снят"))
  const map = suggest(sheet)
  expect(unmapped(sheet, map)).toEqual(["снят"])
  expect(convert(sheet, map, new Map()).split("\n")[1]).toContain(",,")
  expect(convert(sheet, map, new Map([["снят", "sold"]])).split("\n")[1]).toContain(",sold,")
})

test("Схема сохраняет только выбранные названия, несовпадение блокирует применение", () => {
  const sheet = read(canonical)
  const map = suggest(sheet)
  map.source = { column: constant, fixed: "special" }
  const text = saveScheme(sheet, map)
  expect(text).not.toContain("special")
  const restored = restoreScheme(sheet, text)
  expect(restored.source.fixed).toBe("")
  expect(checkMapping(sheet, restored).size).toBe(1)
  expect(() => convert(sheet, restored, new Map())).toThrow()
  expect(() => restoreScheme(read(canonical.replace("price", "price_v2")), text)).toThrow()
  for (const json of [
    "",
    "null",
    "[]",
    "{}",
    text.replace('"price": "price"', '"price": "floor"'),
    text.replace('"price": "price"', '"price": null'),
    text.replace('"version": 1', '"version": 2'),
  ])
    expect(() => restoreScheme(sheet, json)).toThrow()
  map.price.column = map.floor.column
  expect(checkMapping(sheet, map).get("price")).toContain("уже")
})

test("Значения с запятыми, пропущенная дата и необработанные поля", () => {
  const sheet = read(canonical)
  const map = suggest(sheet)
  map.event_at = { column: constant, fixed: "15.12.2025 09:00" }
  expect(() => convert(sheet, map, new Map())).toThrow()
  map.event_at.fixed += " +04:00"
  map.complex = { column: constant, fixed: 'Дом, ЖК "Бриз"' }
  expect(read(convert(sheet, map, new Map())).rows[0][2]).toBe('Дом, ЖК "Бриз"')
})

test("Отчёт повторно открывается с запятыми и безопасными текстовыми значениями", () => {
  const content = issueReport([
    { row: 2, field: "source", reason: 'Допустимы "ID", буквы и номера' },
    { row: 3, field: "=A1", reason: " +123" },
  ])
  expect(read(content).rows).toEqual([
    ["2", "Источник", 'Допустимы "ID", буквы и номера'],
    ["3", "'=A1", "' +123"],
  ])
})
