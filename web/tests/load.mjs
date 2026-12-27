import { chromium } from "@playwright/test"

const origin = process.argv[2]
const count = Number(process.argv[3])
if (!/^http:\/\/127\.0\.0\.1:[0-9]+$/.test(origin) || count !== 20)
  throw Error("Нужен отдельный локальный стенд на 20 клиентов")
const launch = await chromium.launch()
const barrier = Promise.withResolvers()
const errors = []
let started = 0
let ready = 0
const elapsed = () => Math.round(1000 * (performance.now() - started)) / 1000

async function observe(index) {
  const page = await launch.newPage({ viewport: { width: 1380, height: 840 }, locale: "ru-RU" })
  page.on("pageerror", (error) => errors.push(error.name))
  let acceptedMs
  let firstResult
  page.on("response", (response) => {
    if (response.url() === origin + "/api/v1/searches" && response.status() === 202)
      acceptedMs = elapsed()
    if (response.url().startsWith(origin + "/api/v1/searches/") && !firstResult) {
      response
        .json()
        .then((group) => {
          const match = group.results.find((row) => row.status === "verified")
          if (match && !firstResult)
            firstResult = {
              type: match.planRevision,
              checked: group.checked,
              lowerMm: match.clearanceMm.lowerBound,
            }
        })
        .catch(() => errors.push("Ответ недоступен"))
    }
  })
  await page.route(
    origin + "/api/v1/searches",
    async (route) => {
      ready++
      if (ready === count) {
        started = performance.now()
        barrier.resolve()
      }
      await barrier.promise
      await route.continue()
    },
    { times: 1 },
  )
  await page.goto(origin, { waitUntil: "domcontentloaded", timeout: 60000 })
  const badge = page.locator("article.result-card .badge.verified").first()
  await badge.waitFor({ state: "visible", timeout: 240000 })
  const firstMs = elapsed()
  await page.locator(".clearance.verified .metrics").waitFor({ state: "visible", timeout: 30000 })
  const detailsMs = elapsed()
  if (
    !acceptedMs ||
    !firstResult ||
    firstResult.lowerMm < 800 ||
    (await badge.innerText()).trim() !== "Подходит"
  )
    throw Error("Нет проверенной карточки")
  return { client: index + 1, firstMs, detailsMs, acceptedMs, ...firstResult }
}
try {
  const results = await Promise.all(Array.from({ length: count }, (_, index) => observe(index)))
  if (errors.length || ready !== count) throw Error("Ошибка в браузере или неполная группа")
  process.stdout.write(JSON.stringify(results))
} finally {
  await launch.close()
}
