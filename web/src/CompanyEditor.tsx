import { useEffect, useRef, useState, type CSSProperties, type RefObject } from "react"
import { Check, Download, History, ImagePlus, Paintbrush, RotateCcw, Save, Upload } from "lucide-react"
import { api, download } from "./api"
import { BrandMark } from "./Brand"
import type { Board, Change, Configuration, Defaults, Org, Setup } from "./catalogTypes"
import { DefaultsEditor } from "./DefaultsEditor"
import { OfficeHours } from "./OfficeHours"
import { Handoffs } from "./Handoffs"
import type { StaffAction } from "./Staff"
import { readableAccent } from "./theme"
import { date, type CompanyBrand } from "./types"
import { Measure } from "./ui"

type Props = {
  team: Board["team"]
  setup: Setup
  apply: Change
  run: StaffAction
  dirty: RefObject<boolean>
}
type Appearance = {
  version: 1
  brand: CompanyBrand
  theme: Org["theme"]
  defaults: Defaults
  image: string | null
}
const colors = ["#6046e7", "#264fab", "#116c73", "#187451", "#a44623", "#a32e55", "#283344"]
const zones = Array.from(new Set(["UTC", "Europe/Moscow", ...Intl.supportedValuesOf("timeZone")]))

async function readLogo(file: File) {
  if (file.size > 1024 ** 2 || !["image/png", "image/jpeg"].includes(file.type))
    throw Error("Выберите PNG или JPEG размером до 1 МиБ.")
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(Error("Не удалось прочитать логотип."))
    reader.onload = () => resolve(String(reader.result).split(",")[1])
    reader.readAsDataURL(file)
  })
}

function styleOf(data: Configuration): Appearance {
  const { experience, organization } = data.profile
  return {
    version: 1,
    brand: { ...experience.brand, logo: null },
    theme: organization.theme,
    defaults: experience.defaults,
    image: data.image,
  }
}

export function CompanyEditor({ setup, apply, run, dirty, team }: Props) {
  const [org, edit] = useState(setup.profile.organization)
  const [sites, setSites] = useState(org.domains.join("\n"))
  const [brand, setBrand] = useState(setup.profile.experience.brand)
  const [booking, schedule] = useState(setup.profile.experience.booking)
  const [defaults, search] = useState(setup.profile.experience.defaults)
  const [image, show] = useState(setup.image)
  const [draft, title] = useState("")
  const [changed, mark] = useState(false)
  const logo = useRef<HTMLInputElement>(null)
  const transfer = useRef<HTMLInputElement>(null)
  const view = useRef<HTMLDivElement>(null)
  const accent = readableAccent(org.theme.primary)
  const touch = (value = true) => {
    dirty.current = value
    mark(value)
  }
  const update = (patch: Partial<CompanyBrand>) => {
    setBrand({ ...brand, ...patch })
    touch()
  }
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => {
      if (dirty.current) event.preventDefault()
    }
    window.addEventListener("beforeunload", protect)
    return () => window.removeEventListener("beforeunload", protect)
  }, [dirty])
  const restore = (data: Configuration) => {
    edit(data.profile.organization)
    setSites(data.profile.organization.domains.join("\n"))
    setBrand(data.profile.experience.brand)
    search(data.profile.experience.defaults)
    schedule(data.profile.experience.booking)
    show(data.image)
    title(data.version === setup.version ? "" : "Из версии " + data.version)
    touch(data.version !== setup.version)
    view.current?.scrollIntoView({ block: "start" })
  }
  const checkReplace = () =>
    !changed || window.confirm("Заменить текущие правки? Сохранённая версия останется без изменений.")
  const preview = async (data: unknown) => {
    const copy = await api<Appearance>("/admin/appearance", "POST", data)
    setBrand(copy.brand)
    search(copy.defaults)
    edit({ ...org, theme: copy.theme })
    show(copy.image)
    title("Из файла")
    touch()
    view.current?.scrollIntoView({ block: "start" })
    return "Проверьте оформление и нажмите «Сохранить настройки» для применения."
  }
  const applyColor = (primary: string) => {
    edit({ ...org, theme: { primary } })
    touch()
  }
  return (
    <>
      <form
        className="settings-form"
        onChange={() => touch()}
        onSubmit={(event) => {
          event.preventDefault()
          apply(async () => {
            const domains = sites.split(/\s+/).filter(Boolean)
            const result = await api<Setup>("/admin/setup", "PUT", {
              expectedVersion: setup.version,
              profile: { organization: { ...org, domains }, experience: { brand, defaults, booking } },
              image: brand.logo ? undefined : image,
            })
            touch(false)
            title("")
            if (result.version === setup.version) restore(result)
            return "Настройки организации сохранены · Версия " + result.version
          })
        }}
      >
        <div className="company-columns" ref={view}>
          <section className="staff-box">
            <h3>
              <Paintbrush size={18} />
              Оформление сайта
            </h3>
            <label>
              Компания в кабинете
              <input
                required
                maxLength={128}
                value={org.name}
                onChange={(e) => edit({ ...org, name: e.target.value })}
              />
            </label>
            <label>
              Название для покупателей
              <input
                required
                maxLength={48}
                value={brand.title}
                onChange={(e) => update({ title: e.target.value })}
              />
            </label>
            <label>
              Подзаголовок
              <input
                maxLength={140}
                placeholder="Подбор квартир по вашей мебели"
                value={brand.subtitle}
                onChange={(e) => update({ subtitle: e.target.value })}
              />
            </label>
            <div className="logo-tools">
              <button type="button" className="secondary" onClick={() => logo.current?.click()}>
                <ImagePlus size={16} />
                {image ? "Заменить логотип" : "Загрузить логотип"}
              </button>
              {image && (
                <button
                  type="button"
                  className="link"
                  onClick={() => {
                    show(null)
                    update({ logo: null })
                  }}
                >
                  Убрать логотип
                </button>
              )}
              <input
                ref={logo}
                className="visually-hidden-file"
                aria-label="Файл логотипа"
                tabIndex={-1}
                type="file"
                accept="image/png,image/jpeg"
                onChange={(e) => {
                  e.stopPropagation()
                  const file = e.target.files?.[0]
                  e.target.value = ""
                  if (file)
                    void run(async () => {
                      const copy = await api<Appearance>("/admin/appearance", "POST", {
                        ...styleOf(setup),
                        image: await readLogo(file),
                      })
                      show(copy.image)
                      update({ logo: null })
                    })
                }}
              />
            </div>
            <p>PNG или JPEG до 1 МиБ и 4 млн пикселей. Без файла используем инициалы бренда.</p>
            <div className="color-row">
              {colors.map((color) => (
                <button
                  type="button"
                  key={color}
                  aria-label={"Цвет " + color}
                  aria-pressed={org.theme.primary === color}
                  style={{ backgroundColor: color }}
                  onClick={() => applyColor(color)}
                >
                  {org.theme.primary === color && <Check size={16} />}
                </button>
              ))}
              <input
                type="color"
                aria-label="Свой цвет"
                value={org.theme.primary}
                onChange={(e) => applyColor(e.target.value)}
              />
            </div>
            <p>
              {org.theme.primary.toUpperCase()}{" "}
              {accent !== org.theme.primary.toLowerCase()
                ? "· Для контраста на белом используем " + accent.toUpperCase()
                : "· Основной цвет"}
            </p>
          </section>
          <div className="appearance-panel">
            <section
              aria-label="Предпросмотр оформления"
              className="style-preview"
              style={{ "--accent": accent } as CSSProperties}
            >
              <span>Предпросмотр</span>
              <div className="style-example">
                <div className="setup-brand">
                  <BrandMark
                    title={brand.title || org.name}
                    src={image ? "data:image/png;base64," + image : undefined}
                  />
                  <strong>{brand.title || org.name}</strong>
                </div>
                <p>{brand.subtitle || "Подбор квартир по вашей мебели"}</p>
                <svg viewBox="0 0 230 105" aria-hidden="true">
                  <path d="M10 10h210v85H10z" fill="#fff" stroke="#424c5c" strokeWidth="4" />
                  <path
                    d="M136 10v50m0 22v13M10 33v35m159 27h29"
                    fill="none"
                    stroke="#424c5c"
                    strokeWidth="4"
                  />
                  <path d="M38 10h64m76 0h21" stroke="#8ac4db" strokeWidth="4" />
                  <g fill="currentColor" fillOpacity=".15" stroke="currentColor" strokeWidth="1.5">
                    <rect x="22" y="46" width="31" height="41" rx="4" />
                    <rect x="22" y="21" width="88" height="27" rx="4" />
                    <path d="M31 21v17h71V21m-47 0v17m24-17v17" fill="none" />
                    <circle cx="87" cy="68" r="13" />
                    <rect x="164" y="20" width="46" height="23" rx="3" />
                    <rect x="178" y="45" width="18" height="15" rx="5" />
                  </g>
                </svg>
                <span className="preview-action">Подобрать квартиру</span>
                {(brand.phone || brand.supportEmail) && (
                  <small>{[brand.phone, brand.supportEmail].filter(Boolean).join(" · ")}</small>
                )}
              </div>
            </section>
            <div className="logo-tools">
              <button
                className="link"
                type="button"
                onClick={() =>
                  download(
                    new Blob([JSON.stringify(styleOf(setup), null, 2)], { type: "application/json" }),
                    "appearance-v" + setup.version + ".json",
                  )
                }
              >
                <Download size={15} />
                Скачать стиль
              </button>
              <button className="link" type="button" onClick={() => transfer.current?.click()}>
                <Upload size={15} />
                Из файла
              </button>
              <input
                ref={transfer}
                className="visually-hidden-file"
                type="file"
                tabIndex={-1}
                aria-label="Файл оформления"
                accept="application/json,.json"
                onChange={(e) => {
                  e.stopPropagation()
                  const file = e.target.files?.[0]
                  e.target.value = ""
                  if (!file || !checkReplace()) return
                  void run(async () => {
                    if (file.size > 1_500_000) throw Error("Файл оформления превышает 1,5 МБ.")
                    let content: unknown
                    try {
                      content = JSON.parse(await file.text())
                    } catch {
                      throw Error("Выберите читаемый JSON-файл оформления.")
                    }
                    return preview(content)
                  })
                }}
              />
            </div>
            <p>
              Переносятся сохранённый стиль, контакты, ссылки и параметры подбора. Тарифы, сайты виджета
              и подключения остаются на сервере.
            </p>
          </div>
        </div>
        <section className="staff-box">
          <h3>Контакты и ссылки</h3>
          <p>
            Покупатели увидят только заполненные поля. Для веб-страниц укажите постоянные ссылки с HTTPS
            без параметров.
          </p>
          <div className="staff-columns">
            {(
              [
                ["phone", "Телефон", "tel"],
                ["supportEmail", "Почта для связи", "email"],
                ["website", "Сайт компании", "url"],
                ["privacyUrl", "Политика конфиденциальности", "url"],
                ["termsUrl", "Условия использования", "url"],
              ] as const
            ).map(([field, label, type]) => (
              <label key={field}>
                {label}
                <input
                  type={type}
                  placeholder={type === "url" ? "https://" : undefined}
                  value={brand[field] || ""}
                  maxLength={type === "tel" ? 30 : 512}
                  onChange={(e) => update({ [field]: e.target.value || null })}
                />
              </label>
            ))}
            <label>
              Часовой пояс
              <input
                required
                list="company-zones"
                maxLength={64}
                value={brand.timeZone}
                onChange={(e) => update({ timeZone: e.target.value })}
              />
            </label>
            <datalist id="company-zones">
              {zones.map((z) => (
                <option key={z} value={z} />
              ))}
            </datalist>
          </div>
        </section>
        <DefaultsEditor
          value={defaults}
          change={(value) => {
            search(value)
            touch()
          }}
        />
        <section className="staff-box">
          <h3>Виджет и подключения</h3>
          <label>
            Разрешённые сайты
            <textarea
              rows={2}
              placeholder="https://example.org"
              value={sites}
              onChange={(e) => setSites(e.target.value)}
            />
          </label>
          <p>
            Для встраивания укажите каждый адрес с HTTPS на отдельной строке без пути и завершающего
            слеша. Оставьте пустым для работы на собственном сайте.
          </p>
          <div className="pair">
            {(["crm", "payment"] as const).map((field) => (
              <label key={field}>
                {field === "crm" ? "CRM" : "Оплата"}
                <select
                  value={org.channels[field] || ""}
                  onChange={(e) => {
                    if (field === "crm" && e.target.value)
                      schedule({
                        ...booking,
                        internal: false,
                        desk: null,
                        buyerUpdates: false,
                        capacity: null,
                      })
                    edit({ ...org, channels: { ...org.channels, [field]: e.target.value || null } })
                  }}
                >
                  <option value="">Отключено</option>
                  {org.channels[field] && !setup[field].includes(org.channels[field]) && (
                    <option disabled value={org.channels[field]}>
                      {org.channels[field]} · недоступно
                    </option>
                  )}
                  {setup[field].map((id) => (
                    <option key={id}>{id}</option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <p>
            Здесь доступны только подключения этой организации. Адреса и ключи настраиваются на сервере.
          </p>
        </section>
        <OfficeHours
          team={team}
          zone={brand.timeZone}
          booking={booking}
          ready={setup.inboxReady}
          crm={!!org.channels.crm}
          active={booking.internal || !!org.channels.crm}
          change={(patch) => {
            schedule({ ...booking, ...patch })
            touch()
          }}
          internal={(on) => {
            if (on) edit({ ...org, channels: { ...org.channels, crm: null } })
            schedule({
              ...booking,
              internal: on,
              ...(on ? { capacity: 1 } : { desk: null, buyerUpdates: false, capacity: null }),
            })
            touch()
          }}
        />
        <section className="staff-box">
          <h3>Тариф для компании</h3>
          <label>
            Название тарифа
            <input
              required
              value={org.tariff.name}
              maxLength={128}
              onChange={(e) => edit({ ...org, tariff: { ...org.tariff, name: e.target.value } })}
            />
          </label>
          <div className="tariff-fields">
            {(["onboarding", "complexMonth", "planLimit"] as const).map((field) => (
              <Measure
                key={field}
                label={
                  {
                    onboarding: "Подключение",
                    complexMonth: "За ЖК в месяц",
                    planLimit: "Планов в месяц",
                  }[field]
                }
                unit={field === "planLimit" ? "шт." : "₽"}
                max={field === "planLimit" ? 1000000 : 1e10}
                factor={field === "planLimit" ? 1 : 100}
                value={org.tariff[field]}
                onChange={(value) => edit({ ...org, tariff: { ...org.tariff, [field]: value } })}
              />
            ))}
          </div>
        </section>
        {!!setup.history.length && (
          <details className="staff-box">
            <summary>
              <History size={17} />
              История настроек · {setup.history.length}
            </summary>
            <p>
              Откройте прежнюю версию для просмотра. При сохранении будет создана новая версия, включая
              тариф и подключения.
            </p>
            {setup.history.map((previous) => (
              <div key={previous.version} className="staff-row">
                <div className="staff-grow">
                  <strong>
                    Версия {previous.version} · {previous.title}
                  </strong>
                  <span>Заменена {date(previous.replacedAt)}</span>
                </div>
                <button
                  type="button"
                  className="secondary"
                  aria-label={"Открыть версию " + previous.version}
                  onClick={() => {
                    if (checkReplace())
                      void run(async () =>
                        restore(await api<Configuration>("/admin/setup/" + previous.version)),
                      )
                  }}
                >
                  Открыть
                </button>
              </div>
            ))}
          </details>
        )}
        <div className="save-settings">
          <span>
            {draft || "Версия " + setup.version}
            {changed ? " · Есть изменения" : ""}
          </span>
          {changed && (
            <button type="button" className="link" onClick={() => restore(setup)}>
              <RotateCcw size={15} />
              Сбросить
            </button>
          )}
          <button
            className="primary"
            disabled={!changed || booking.noticeMinutes >= booking.daysAhead * 1440}
          >
            <Save size={16} />
            Сохранить настройки
          </button>
        </div>
      </form>
      <Handoffs apply={apply} />
    </>
  )
}
