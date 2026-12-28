export type Point = [number, number]
export type Status = "verified" | "needs_measurement" | "conflict" | "unresolved"
export type Angle = 0 | 90 | 180 | 270
export type Position = { roomId: string; x: number; y: number; angle: Angle }
export type Placement = Position & { itemId: string }
export type Kind = "sofa" | "desk" | "bed" | "closet" | "table" | "other"
export type Item = {
  id: string
  name: string
  kind: Kind
  widthMm: number
  depthMm: number
  frontMm: number
  marginMm: number
  rotations: Angle[]
  allowedRooms: string[]
  fixed: Position | null
}
export type Furniture = { id: string; parentId: string | null; items: Item[] }
export type Door = { id: string; start: Point; end: Point; swing: -1 | 0 | 1; angle: number }
export type WindowLine = Pick<Door, "id" | "start" | "end">
export type Obstacle = {
  id: string
  kind: "radiator" | "column" | "cabinet" | "forbidden"
  outline: Point[]
}
export type Plan = {
  id: string
  typeId: string
  title: string
  rooms: { id: string; name: string; outline: Point[] }[]
  doors: Door[]
  windows: WindowLine[]
  obstacles: Obstacle[]
  toleranceMm: number
  checked: boolean
  source: string
  reviewedBy: string | null
  extractor: string
  calibration?: { xMmPx: number; yMmPx: number; originPx: Point; rotation: Angle } | null
}
export type Route = { from: string; to: string; widthMm: number }
export type Weights = { desks_near_window: number; separate_desks: number; free_center: number }
export type Filters = { city: string; maxPrice: number | null; rooms: number | null }
export type Draft = {
  furniture: Furniture
  route: Route
  preferences: Weights
  filters: Filters
  planIds: string[]
}
export type Unit = {
  id: string
  building: string
  city: string
  rooms: number
  price: number
  floor: number
  stale: boolean
  complexId: string
  planRevision: string
}
export type Result = {
  planRevision: string
  status: Status
  units: Unit[]
  clearanceMm: { nominal: number; lowerBound: number } | null
  violations: { code: string; message: string; objects: string[] }[]
}
export type CompanyBrand = {
  title: string
  subtitle: string
  logo: string | null
  website: string | null
  phone: string | null
  supportEmail: string | null
  privacyUrl: string | null
  termsUrl: string | null
  timeZone: string
}
export type Site = {
  org: string
  brand: CompanyBrand
  primary: string
  city: string
  widthMm: number
}
export type Snapshot = Result & {
  site?: Site | null
  id: string
  plan: Plan
  furniture: Furniture
  route: Route
  positions: Placement[]
  trajectory: Point[]
  stale: boolean
  searchId: string
  createdAt: string
}
export type Card = Result & { title: string; area: number; layoutId: string }
export type Progress = {
  replacementId: string | null
  id: string
  state: "pending" | "running" | "complete" | "cancelled" | "failed"
  total: number
  query: {
    furnitureRevision: string
    route: Route
    planRevisions: string[]
    city: string | null
    maxPrice: number | null
    rooms: number | null
    preferences: { goal: keyof Weights; weight: number }[]
  }
  checked: number
  results: Card[]
}
export type Session = {
  site?: Site | null
  org: string
  name: string
  actor: string
  email: string | null
  projects: { id: string; name: string; role: "owner" | "viewer" | "editor"; expiresAt: string | null }[]
  role: "admin" | "editor" | "sales" | "annotator" | null
  elevated: boolean
  elevatedUntil?: string | null
  staffInvited?: boolean
  recognitionEnabled?: boolean
  catalogRevision: string
  widgetComplex: string | null
  variant: "standard" | "widget" | null
  credits: number
  theme: { primary?: string; title?: string }
}
export type Asset = { id: string; pages: Point[]; size: number; mime: string }
export type Workspace = {
  furniture: Furniture[]
  plans: Plan[]
  assets: Asset[]
  layouts: {
    id: string
    searchId: string
    planId: string
    title: string
    createdAt: string
    stale: boolean
    status: Status
    clearanceMm: Result["clearanceMm"]
  }[]
  comments: { id: string; layoutId: string; objectId: string; body: string; createdAt: string }[]
  shares: { id: string; layoutId: string; expiresAt: string }[]
}
export type Job = { id: string; state: string; error: string | null; output?: unknown }
export type Started = { id: string }
export const uuid = () => crypto.randomUUID()
export const size = (n: number) => (n / 10).toLocaleString("ru-RU", { maximumFractionDigits: 1 })
export const price = (n: number) =>
  n.toLocaleString("ru-RU", {
    minimumFractionDigits: Number.isInteger(n) ? 0 : 2,
    maximumFractionDigits: 2,
  }) + " ₽"
export const date = (d: string) =>
  new Date(d).toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  })
export const names: Record<Status, string> = {
  verified: "Подходит",
  needs_measurement: "Нужен замер",
  conflict: "Конфликт",
  unresolved: "Не найдено",
}
export const passage: Route = { from: "entrance", to: "balcony", widthMm: 800 }
export const weights: Weights = { desks_near_window: 3, separate_desks: 0, free_center: 0 }
export function draftOf(furniture: Furniture, site?: Site | null, embedded = false): Draft {
  return {
    furniture,
    route: { ...passage, widthMm: site?.widthMm ?? passage.widthMm },
    preferences: weights,
    filters: { city: embedded ? "" : (site?.city ?? ""), maxPrice: null, rooms: null },
    planIds: [],
  }
}
type SavedDraft = { next: Draft; at: number; layout?: string }

export function readDraft(raw: string): SavedDraft | null {
  try {
    const saved: SavedDraft = JSON.parse(raw)
    const { furniture, route, preferences, filters, planIds } = saved.next
    const age = Date.now() - saved.at
    if (
      !Number.isSafeInteger(saved.at) ||
      age < 0 ||
      age >= 86400000 ||
      (saved.layout !== undefined && typeof saved.layout !== "string") ||
      typeof furniture.id !== "string" ||
      !Array.isArray(furniture.items) ||
      !furniture.items.every(validItem) ||
      typeof route.from !== "string" ||
      typeof route.to !== "string" ||
      !Number.isSafeInteger(route.widthMm) ||
      !Object.values(preferences).every(Number.isFinite) ||
      !Object.keys(weights).every((key) => Object.hasOwn(preferences, key)) ||
      typeof filters.city !== "string" ||
      !(filters.rooms === null || Number.isSafeInteger(filters.rooms)) ||
      !(filters.maxPrice === null || Number.isFinite(filters.maxPrice)) ||
      !Array.isArray(planIds) ||
      !planIds.every((id) => typeof id === "string")
    )
      return null
    return saved
  } catch {
    return null
  }
}

function validItem(item: Item) {
  const { id, kind, name, widthMm, depthMm, frontMm, marginMm, rotations, allowedRooms, fixed } = item
  return (
    typeof id === "string" &&
    typeof name === "string" &&
    ["sofa", "desk", "bed", "closet", "table", "other"].includes(kind) &&
    [widthMm, depthMm, frontMm, marginMm].every(Number.isFinite) &&
    Array.isArray(rotations) &&
    rotations.every((angle) => [0, 90, 180, 270].includes(angle)) &&
    Array.isArray(allowedRooms) &&
    allowedRooms.every((room) => typeof room === "string") &&
    (fixed === null ||
      (typeof fixed.roomId === "string" && [fixed.x, fixed.y, fixed.angle].every(Number.isFinite)))
  )
}

export function draftFromSearch(furniture: Furniture, query: Progress["query"]): Draft {
  const { preferences, city, rooms, maxPrice, planRevisions, route } = query
  const draft = draftOf(furniture)
  for (const entry of preferences)
    draft.preferences = { ...draft.preferences, [entry.goal]: entry.weight }
  return { ...draft, route, filters: { city: city || "", rooms, maxPrice }, planIds: planRevisions }
}
export function rectangle(x: number, y: number, w: number, h: number): Point[] {
  return [
    [x, y],
    [x + w, y],
    [x + w, y + h],
    [x, y + h],
    [x, y],
  ]
}
export function newRoom(width = 4500, height = 3400): Plan {
  return {
    id: uuid(),
    typeId: uuid(),
    title: "Моя комната",
    source: "manual",
    extractor: "manual",
    reviewedBy: null,
    rooms: [{ id: "living", name: "Гостиная", outline: rectangle(0, 0, width, height) }],
    doors: [
      { id: "entrance", start: [0, 900], end: [0, 2100], swing: 0, angle: 90 },
      { id: "balcony", start: [width, 900], end: [width, 2100], swing: 0, angle: 90 },
    ],
    windows: [
      { id: "north", start: [Math.round(width * 0.2), height], end: [Math.round(width * 0.8), height] },
    ],
    obstacles: [],
    toleranceMm: 25,
    checked: false,
  }
}
export const templates: Record<Kind, [string, number, number, number]> = {
  sofa: ["Диван", 2200, 950, 0],
  desk: ["Рабочий стол", 1200, 700, 700],
  bed: ["Кровать", 1600, 2000, 0],
  closet: ["Шкаф", 1500, 600, 800],
  table: ["Обеденный стол", 1400, 800, 600],
  other: ["Свой предмет", 800, 600, 0],
}
export function buildItem(kind: Kind): Item {
  const [name, widthMm, depthMm, frontMm] = templates[kind]
  return {
    id: uuid(),
    name,
    kind,
    widthMm,
    depthMm,
    frontMm,
    marginMm: 50,
    rotations: [0, 90, 180, 270],
    allowedRooms: [],
    fixed: null,
  }
}
