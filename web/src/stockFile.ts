export const columns = [
  ["source", "Источник", "Код источника"],
  ["complex_id", "Код ЖК", "ID ЖК", "Код комплекса"],
  ["complex", "ЖК", "Название ЖК", "Жилой комплекс", "Комплекс"],
  ["city", "Город"],
  ["building_id", "Код корпуса", "ID корпуса", "Код дома"],
  ["building", "Корпус", "Дом", "Название корпуса"],
  ["unit_id", "Код квартиры", "ID квартиры", "Лот", "Код лота", "ID лота"],
  ["type_id", "Код планировки", "ID планировки", "Код типа", "Код типа планировки"],
  ["rooms", "Комнат", "Число комнат", "Количество комнат", "Комнатность"],
  ["floor", "Этаж"],
  ["price", "Цена", "Стоимость", "Стоимость в рублях", "Цена руб", "Цена ₽"],
  ["status", "Статус", "Статус квартиры", "Статус лота"],
  ["event_at", "Время обновления", "Дата обновления", "Актуальность", "Дата события"],
] as const

type Name = (typeof columns)[number][0]
export type Slot = { column: number; fixed: string }
export type Mapping = Record<Name, Slot>
export type Sheet = {
  encoding: string
  separator: string
  header: string[]
  rows: string[][]
}
export const unassigned = -1
export const constant = -2
export const common = new Set<Name>([
  "source",
  "complex_id",
  "complex",
  "city",
  "building_id",
  "building",
  "type_id",
  "event_at",
])
export const heading = columns.map(([id]) => id).join(",")

function normalized(value: string) {
  return value
    .trim()
    .toLowerCase()
    .replace(/ё/g, "е")
    .replace(/[\s._-]+/g, " ")
}

function separator(text: string) {
  const counts = [",", ";", "\t"].map((value) => ({ value, count: 0 }))
  let quoted = false
  for (const char of text) {
    if (char === "\n" || char === "\r") break
    if (char === '"') quoted = !quoted
    if (quoted) continue
    for (const entry of counts) if (entry.value === char) entry.count++
  }
  counts.sort((a, b) => b.count - a.count)
  if (!counts[0].count || counts[0].count === counts[1].count)
    throw Error(
      "Проверьте разделитель в первой строке. Подойдут запятая, точка с запятой или табуляция.",
    )
  return counts[0].value
}

function records(text: string, sep: string) {
  const all: string[][] = []
  let row: string[] = []
  let token = ""
  let quoted = false
  let closed = false
  const finish = () => {
    if (row.length >= 128) throw Error("Допустимо до 128 столбцов")
    row.push(token.trim())
    token = ""
    closed = false
  }
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quoted) {
      if (c !== '"') token += c
      else if (text[i + 1] === '"') {
        token += c
        i++
      } else {
        quoted = false
        closed = true
      }
    } else if (c === sep) finish()
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++
      finish()
      all.push(row)
      if (all.length > 2001) throw Error("За один раз можно проверить 2 000 строк")
      row = []
    } else if (c === '"' && !token && !closed) quoted = true
    else if (closed || c === '"') throw Error("Проверьте кавычки в записи " + (all.length + 1))
    else token += c
    if (token.length > 8192) throw Error("Слишком длинное значение в записи " + (all.length + 1))
  }
  if (quoted) throw Error("Закройте кавычки в записи " + (all.length + 1))
  if (token || closed || row.length) {
    finish()
    all.push(row)
  }
  if (all.length > 2001) throw Error("За один раз можно проверить 2 000 строк")
  const [header, ...rows] = all
  if (!header || !rows.length) throw Error("Нет строк после заголовка")
  if (header.some((name) => !name || name.length > 120 || /[\r\n]/.test(name)))
    throw Error("Назовите каждый столбец. До 120 символов без переноса.")
  if (new Set(header.map(normalized)).size !== header.length)
    throw Error("В первой строке повторяются названия столбцов. Уточните их перед загрузкой.")
  const wrong = rows.findIndex((values) => values.length !== header.length)
  if (wrong !== -1) throw Error("Число столбцов не совпадает с заголовком. Запись " + (wrong + 2))
  return { header, rows }
}

export function readSheet(bytes: ArrayBuffer): Sheet {
  if (bytes.byteLength > 2000000) throw Error("Выберите файл до 2 МБ")
  const prefix = new Uint8Array(bytes, 0, Math.min(2, bytes.byteLength))
  let encoding =
    prefix[0] === 255 && prefix[1] === 254
      ? "UTF-16LE"
      : prefix[0] === 254 && prefix[1] === 255
        ? "UTF-16BE"
        : "UTF-8"
  let text: string
  try {
    text = new TextDecoder(encoding, { fatal: true }).decode(bytes)
  } catch {
    if (encoding !== "UTF-8") throw Error("Сохраните таблицу в UTF-8")
    encoding = "Windows-1251"
    text = new TextDecoder(encoding).decode(bytes)
  }
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffd]/.test(text))
    throw Error("Выберите текстовую таблицу CSV. Сохраните книгу в формате CSV UTF-8.")
  const marker = /^sep=([,;\t])(?:\r\n|\n|\r)/i.exec(text)
  if (marker) text = text.slice(marker[0].length)
  const sep = marker?.[1] ?? separator(text)
  return { encoding, separator: sep, ...records(text, sep) }
}

export function suggest(sheet: Sheet): Mapping {
  const result = {} as Mapping
  for (const field of columns) {
    const labels = field.map(normalized)
    const matches = sheet.header.flatMap((name, i) => (labels.includes(normalized(name)) ? [i] : []))
    result[field[0]] = { column: matches.length === 1 ? matches[0] : unassigned, fixed: "" }
  }
  return result
}

export function checkMapping(sheet: Sheet, map: Mapping) {
  const used = new Set<number>()
  const issues = new Map<Name, string>()
  for (const [id] of columns) {
    const { column, fixed } = map[id]
    if (column === constant && common.has(id)) {
      if (!fixed.trim()) issues.set(id, "Укажите общее значение")
    } else if (!Number.isInteger(column) || column < 0 || column >= sheet.header.length)
      issues.set(id, "Выберите столбец")
    else if (used.has(column)) issues.set(id, "Столбец уже используется")
    else used.add(column)
  }
  return issues
}

export function saveScheme(sheet: Sheet, map: Mapping) {
  const fields = Object.fromEntries(columns.map(([key]) => [key, sheet.header[map[key].column] ?? null]))
  return JSON.stringify({ format: "spacefit-csv", version: 1, fields }, null, 2)
}

export function restoreScheme(sheet: Sheet, text: string): Mapping {
  let data
  try {
    data = JSON.parse(text)
  } catch {
    throw Error("Выберите схему в формате JSON")
  }
  if (
    data?.format !== "spacefit-csv" ||
    data.version !== 1 ||
    typeof data.fields !== "object" ||
    !data.fields ||
    Array.isArray(data.fields) ||
    Object.keys(data.fields).length !== columns.length
  )
    throw Error("Неизвестный формат схемы")
  const map = {} as Mapping
  const used = new Set<number>()
  for (const [id, title] of columns) {
    const input = data.fields[id]
    if (input === null && common.has(id)) {
      map[id] = { column: constant, fixed: "" }
      continue
    }
    if (typeof input !== "string") throw Error("Проверьте поле схемы «" + title + "»")
    const index = sheet.header.findIndex((name) => normalized(input) === normalized(name))
    if (index < 0 || used.has(index))
      throw Error("Схема не подходит для поля «" + title + "». Проверьте столбцы файла.")
    used.add(index)
    map[id] = { column: index, fixed: "" }
  }
  return map
}

export const states = [
  ["available", "Свободна", "свободно", "в продаже", "доступна"],
  ["reserved", "Бронь", "забронирована", "забронировано", "забронирован", "резерв"],
  ["sold", "Продана", "продано", "продан"],
] as const

export function stage(value: string) {
  return states.find((choices) =>
    choices.some((item) => item.toLowerCase() === value.trim().toLowerCase()),
  )?.[0]
}

function rubles(value: string) {
  const whole = /^(\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[,.]0{1,2})?\s*(?:₽|руб\.?)?$/i.exec(value)
  return whole ? whole[1].replace(/\s/g, "") : ""
}

function timestamp(value: string) {
  const local = /^(\d{2})\.(\d{2})\.(\d{4})[ T](\d{2}:\d{2}(?::\d{2})?)\s*(Z|[+-]\d\d:\d\d)$/.exec(value)
  if (local) return local[3] + "-" + local[2] + "-" + local[1] + "T" + local[4] + local[5]
  return /^\d{4}-\d\d-\d\d[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)
    ? value
    : ""
}

export function asText(value: string, id: Name, overrides: Map<string, string>) {
  if (id === "price") return rubles(value)
  if (id === "rooms" && value.toLowerCase() === "студия") return "0"
  if (id === "event_at") return timestamp(value)
  if (id === "status") return stage(value) ?? overrides.get(value) ?? ""
  return value
}

export function unmapped(sheet: Sheet, map: Mapping) {
  const index = map.status.column
  const values = new Set<string>()
  if (index >= 0)
    for (const row of sheet.rows) {
      const value = row[index]
      if (value && value.length <= 50 && !stage(value)) values.add(value)
      if (values.size > 10) break
    }
  return [...values]
}

function quoted(value: string) {
  return /[",\r\n]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value
}

export function convert(sheet: Sheet, map: Mapping, overrides: Map<string, string>) {
  if (checkMapping(sheet, map).size) throw Error("Заполните все поля сопоставления")
  if (map.event_at.column === constant && !timestamp(map.event_at.fixed.trim()))
    throw Error("Укажите общее время обновления с часовым поясом")
  const rows = sheet.rows.map((row) =>
    columns
      .map(([id]) => {
        const { column, fixed } = map[id]
        const value = column === constant ? fixed.trim() : row[column]
        return quoted(asText(value, id, overrides))
      })
      .join(","),
  )
  const text = [heading, ...rows].join("\n")
  if (new TextEncoder().encode(text).byteLength > 2000000)
    throw Error("После преобразования таблица больше 2 МБ. Разделите её на части.")
  return text
}

export function issueLabel(field: string) {
  return columns.find(([key]) => key === field)?.[1] ?? (field === "row" ? "Строка" : field)
}

export function issueReport(rows: { row: number; field: string; reason: string }[]) {
  const cell = (value: string) => quoted(/^[\s]*[=+@-]/.test(value) ? "'" + value : value)
  return (
    "\ufeff" +
    [
      "Строка,Поле,Причина",
      ...rows.map(({ row, field, reason }) => [row, cell(issueLabel(field)), cell(reason)].join(",")),
    ].join("\r\n")
  )
}
