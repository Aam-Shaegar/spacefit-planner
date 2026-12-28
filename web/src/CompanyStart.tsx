import { ArrowUpRight, Check, ChevronRight, CircleCheck, CircleDashed } from "lucide-react"
import type { Board, Setup } from "./catalogTypes"
import type { Tab } from "./Catalog"
import { BrandMark } from "./Brand"
import { readableAccent } from "./theme"
import type { CSSProperties } from "react"

export function CompanyStart({
  setup,
  data,
  go,
  org,
}: {
  setup: Setup
  data: Board
  go: (tab: Tab) => void
  org: string
}) {
  const { brand, booking } = setup.profile.experience
  const { domains, channels, theme } = setup.profile.organization
  const steps: { name: string; detail: string; tab: Tab; ready: boolean }[] = [
    {
      name: "Оформление и контакты",
      detail: setup.version
        ? "Сохранена версия " + setup.version
        : "Добавьте логотип, выберите основной цвет и укажите контакты.",
      tab: "Настройки",
      ready: setup.version > 0,
    },
    {
      name: "Квартиры и цены",
      detail: setup.complexes
        ? "Жилых комплексов · " + setup.complexes + "   /   Типов планировок · " + data.types.length
        : "Создайте первую карточку вручную или загрузите CSV в разделе «Импорт».",
      tab: "Квартиры",
      ready: setup.complexes > 0,
    },
    {
      name: "Публикация планировок",
      detail: setup.published
        ? "Опубликовано типов · " + setup.published + "   /   Доступно квартир · " + setup.available
        : "Проверьте размеры и контуры, подтвердите право на показ.",
      tab: "Планировки",
      ready: setup.published > 0 && setup.available > 0,
    },
    {
      name: "Актуальность каталога",
      detail:
        data.openIssues || setup.stale
          ? "Открытых ошибок · " + data.openIssues + "   /   Устаревших предложений · " + setup.stale
          : setup.available
            ? "Цены и статусы актуальны. Открытых ошибок нет."
            : "Обновляйте цены и наличие, чтобы покупатели видели доступные квартиры.",
      tab: data.openIssues ? "Ошибки" : "Импорт",
      ready: !!setup.available && !data.openIssues && !setup.stale,
    },
  ]
  const done = steps.filter((s) => s.ready).length
  const links: { name: string; detail: string; tab: Tab }[] = [
    { name: "Сотрудники", detail: "С доступом · " + data.team.length, tab: "Сотрудники" },
    {
      name: "Встраивание",
      detail: domains.length ? "Сайтов · " + domains.length : "Подключить виджет",
      tab: "Виджет",
    },
    {
      name: "Заявки",
      detail: booking.internal
        ? "Приём в кабинете"
        : channels.crm
          ? "CRM · " + channels.crm
          : "Настроить приём",
      tab: booking.internal || channels.crm ? "Продажи" : "Настройки",
    },
  ]
  return (
    <div className="company-start">
      <section className="setup-hero">
        <div>
          <div className="setup-brand">
            <BrandMark
              title={brand.title}
              src={setup.image ? "data:image/png;base64," + setup.image : undefined}
            />
            <strong>{brand.title}</strong>
          </div>
          <h3>{done === steps.length ? "Каталог опубликован" : "Подготовьте каталог к показу"}</h3>
          <p>
            Готово {done} из {steps.length} шагов{setup.development ? " · Тестовая среда" : ""}
          </p>
          <div className="setup-track">
            {steps.map((step) => (
              <span key={step.name} data-ready={step.ready} />
            ))}
          </div>
        </div>
        <a className="secondary" target="_blank" rel="noreferrer" href={"/?org=" + org}>
          Открыть сайт <ArrowUpRight size={17} />
        </a>
      </section>
      <section className="setup-list">
        {steps.map((step, i) => (
          <button key={step.name} onClick={() => go(step.tab)}>
            <span className="step-count" data-ready={step.ready}>
              {step.ready ? <Check size={18} /> : i + 1}
            </span>
            <span className="staff-grow">
              <strong>{step.name}</strong>
              <span>{step.detail}</span>
            </span>
            <ChevronRight size={17} />
          </button>
        ))}
      </section>
      <div className="setup-options">
        {links.map((item) => (
          <button key={item.name} onClick={() => go(item.tab)}>
            <span className="staff-grow">
              <strong>{item.name}</strong>
              <span>{item.detail}</span>
            </span>
            <ChevronRight size={17} />
          </button>
        ))}
      </div>
      <div
        className="setup-services"
        style={{ "--accent": readableAccent(theme.primary) } as CSSProperties}
      >
        <strong>Конфигурация сервера</strong>
        {(
          [
            ["Почта", setup.email],
            ["Файлы", setup.storage],
            ["Распознавание", setup.recognition],
            ["Оплата", !!channels.payment],
          ] as const
        ).map(([name, on]) => (
          <span key={name}>
            {on ? <CircleCheck size={16} /> : <CircleDashed size={16} />} {name} ·{" "}
            {on ? "вкл." : "выкл."}
          </span>
        ))}
        <button className="link" onClick={() => go("Состояние")}>
          Диагностика
        </button>
        <button className="link" onClick={() => go("Запуск")}>
          Проверка запуска
        </button>
      </div>
    </div>
  )
}
