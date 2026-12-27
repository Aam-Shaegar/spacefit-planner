import { useLayoutEffect } from "react"
import { Mail, Phone, Globe2, ArrowUpRight } from "lucide-react"
import { readableAccent } from "./theme"
import type { Site, CompanyBrand } from "./types"
import "./brand.css"

const monogram = (title: string) =>
  title
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase()

export function BrandMark({ title, src }: { title: string; src?: string }) {
  if (src || title === "SpaceFit") return <img src={src || "/mark.svg"} alt="" width="34" height="34" />
  return (
    <span aria-hidden="true" className="business-mark">
      {monogram(title)}
    </span>
  )
}

function logoUrl(site?: Site | null) {
  return site?.brand.logo ? "/api/v1/brand/" + site.org + "/" + site.brand.logo : undefined
}

export function Wordmark({ site, embedded }: { site?: Site | null; embedded: boolean }) {
  const title = site?.brand.title || "SpaceFit"
  const src = logoUrl(site)
  return (
    <a
      className="brand"
      title={title}
      href={embedded ? undefined : "/" + (site ? "?org=" + site.org : "")}
      aria-label={title + ", главная"}
    >
      <BrandMark title={title} src={src} />
      <span className="wordmark">{title}</span>
    </a>
  )
}

export function CompanyLinks({
  brand,
  documentsOnly = false,
}: {
  brand?: CompanyBrand
  documentsOnly?: boolean
}) {
  if (!brand) return null
  const contact = !documentsOnly && (brand.website || brand.phone || brand.supportEmail)
  const documents = brand.privacyUrl || brand.termsUrl
  if (!contact && !documents) return null
  return (
    <div className="company-links">
      {contact && (
        <>
          {brand.phone && (
            <a href={"tel:" + brand.phone.replace(/[^+\d]/g, "")}>
              <Phone />
              {brand.phone}
            </a>
          )}
          {brand.supportEmail && (
            <a href={"mailto:" + brand.supportEmail}>
              <Mail />
              {brand.supportEmail}
            </a>
          )}
          {brand.website && (
            <a href={brand.website} rel="noreferrer" target="_blank">
              <Globe2 />
              Сайт компании
            </a>
          )}
        </>
      )}
      {brand.privacyUrl && (
        <a href={brand.privacyUrl} rel="noreferrer" target="_blank">
          Политика конфиденциальности
          <ArrowUpRight />
        </a>
      )}
      {brand.termsUrl && (
        <a href={brand.termsUrl} rel="noreferrer" target="_blank">
          Условия использования
          <ArrowUpRight />
        </a>
      )}
    </div>
  )
}

export function useIdentity(site?: Site | null) {
  useLayoutEffect(() => {
    if (!site) return
    const { brand } = site
    const accent = readableAccent(site.primary)
    const style = document.documentElement.style
    style.setProperty("--accent", accent)
    style.setProperty("--pale", "color-mix(in srgb, " + accent + " 8%, white)")
    document.title = brand.title + " — " + (brand.subtitle || "подбор квартир по мебели")
    const mark = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
    if (mark) {
      const img = logoUrl(site)
      if (img || brand.title === "SpaceFit") {
        mark.type = img ? "image/png" : "image/svg+xml"
        mark.href = img || "/mark.svg"
      } else {
        const canvas = document.createElement("canvas")
        canvas.width = 64
        canvas.height = 64
        const context = canvas.getContext("2d")
        if (context) {
          context.fillStyle = accent
          context.fillRect(0, 0, 64, 64)
          context.fillStyle = "#fff"
          context.textAlign = "center"
          context.font = "bold 34px sans-serif"
          context.fillText(monogram(brand.title), 32, 44, 58)
          mark.type = "image/png"
          mark.href = canvas.toDataURL()
        }
      }
    }
    const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    if (meta) meta.content = accent
  }, [site?.brand.title, site?.brand.subtitle, site?.brand.logo, site?.primary, site?.org])
}
