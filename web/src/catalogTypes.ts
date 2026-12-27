import type { Asset, Session, CompanyBrand, Item } from "./types"
export type Role = NonNullable<Session["role"]>
export const roleNames: Record<Role, string> = {
  admin: "Администратор",
  editor: "Редактор",
  sales: "Менеджер",
  annotator: "Разметчик",
}
export type Org = {
  name: string
  domains: string[]
  theme: { primary: string }
  tariff: { name: string; onboarding: number; complexMonth: number; planLimit: number }
  channels: { crm: string | null; payment: string | null }
}
export type Starter = Pick<Item, "kind" | "name" | "widthMm" | "depthMm" | "frontMm" | "marginMm">
export type Defaults = { city: string; widthMm: number; items: Starter[] | null }
export type Booking = {
  capacity: number | null
  buyerUpdates: boolean
  desk: string | null
  internal: boolean
  weekdays: number[]
  opens: number
  closes: number
  noticeMinutes: number
  daysAhead: number
  closedDates: string[]
}
export type Experience = { brand: CompanyBrand; defaults: Defaults; booking: Booking }
export type CompanyProfile = { organization: Org; experience: Experience }
export type Configuration = { profile: CompanyProfile; version: number; image: string | null }
export type Setup = Configuration & {
  history: { version: number; title: string; replacedAt: string; replacedBy: string }[]
  published: number
  available: number
  complexes: number
  stale: number
  crm: string[]
  payment: string[]
  inboxReady: boolean
  storage: boolean
  email: boolean
  recognition: boolean
  development: boolean
}
export type TypeInfo = {
  stopped: boolean
  typeId: string
  source: string
  currentId: string
  publishedId: string | null
  title: string
  checked: boolean
  quantity: number
  available: number
}
export type Listing = {
  id: string
  typeId: string
  price: number
  status: "available" | "reserved" | "sold" | "missing"
  eventAt: string
  source: string
  buildingId: string
  complexId: string
  building: string
  city: string
  complex: string
  rooms: number
  floor: number
}
export type Stock = Omit<Listing, "id"> & { unitId: string }
export type Issue = { row: number; field: string; reason: string }
export type Report = { id: string; accepted: number; rows: Stock[]; errors: Issue[] }
export type Batch = {
  id: string
  kind: string
  job: string | null
  state: string | null
  readyAt: string | null
  receivedAt: string
  accepted: number
  result: {
    applied?: number
    ignored?: number
    accepted?: number
    errors?: Issue[]
    unconfirmed?: number
    missing?: number
    available?: number
  } | null
}
export type Board = {
  organization: Org | null
  revision: string
  team: { actor: string; role: Role; email: string | null }[]
  issues: { id: string; assignee: string; detail: string; rowNo: number; batch: string | null }[]
  openIssues: number
  publications: {
    actor: string
    typeId: string
    planId: string
    source: string
    publishedAt: string
    oldId: string | null
  }[]
  drawings: { typeId: string; asset: Asset }[]
  types: TypeInfo[]
  batches: Batch[]
  units: Listing[]
  events: { actor: string; action: string; subject: string; occurredAt: string }[]
  searches: number
  verified: number
}
export type Change = (action: () => Promise<string>) => void
