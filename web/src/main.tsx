import "@fontsource-variable/onest"
import "./style.css"
import "./dialogs.css"
import { createRoot } from "react-dom/client"
import { useEffect, useRef, useState } from "react"
import {
  Building2,
  CalendarDays,
  ArrowLeft,
  ArrowLeftRight,
  Box,
  Check,
  ChevronRight,
  CircleHelp,
  Download,
  FileUp,
  Folder,
  History,
  LayoutGrid,
  PencilRuler,
  Redo2,
  RotateCw,
  Share2,
  Undo2,
  UserRound,
  X,
} from "lucide-react"
import { api, download, message, pause, waitJob, RequestError } from "./api"
import {
  draftOf,
  draftFromSearch,
  readDraft,
  uuid,
  type Draft,
  type Unit,
  type Job,
  type Position,
  type Session,
  type Snapshot,
  type Started,
  type Workspace,
  type Progress,
} from "./types"
import { Busy, IconButton, Modal, Notice } from "./ui"
import { FurniturePanel, Detail } from "./FurniturePanel"
import { Palette } from "./FurnitureArt"
import { PlanEditor, positionsOf } from "./PlanEditor"
import { SearchResults, ClearanceCard, ApartmentList } from "./SearchResults"
import { Profile, Projects, Compare, Share } from "./Projects"
import { PlanImport } from "./PlanImport"
import { useSource } from "./Source"
import { Staff } from "./Staff"
import { ApproveComparison, type Approval, type Quote } from "./Payments"
import { CompanyLinks, Wordmark, useIdentity } from "./Brand"
import { Visit, Visits, Ordinary } from "./Visits"
import { announce, embedded, frameSession, tabStore, draftStore } from "./frame"

type Page = "settings" | "plan" | "results"
type Dialog =
  | "visit"
  | "visits"
  | "staff"
  | "account"
  | "projects"
  | "share"
  | "details"
  | "help"
  | "compare"
  | "upload"
  | "editPlan"
  | "manualPlan"
  | "export"
  | "limitations"
  | null
const sessionParams = new URLSearchParams(location.hash.slice(1))
const org = new URLSearchParams(location.search).get("org")
const shareToken = embedded ? null : sessionParams.get("share")
const paymentReturn = !embedded && sessionParams.has("payment")
const loginToken = embedded ? null : sessionParams.get("login")
const sessionUrl = "/session" + (org ? "?organization=" + encodeURIComponent(org) : "")
const keyFor = (id: string) => "spacefit-draft-" + id
const viewKey = (id: string) => "spacefit-view-" + id
const writable = () => window.navigator.onLine

function App() {
  const [approval, ask] = useState<Approval>()
  const [appointment, pickUnit] = useState<Unit>()
  const [info, setInfo] = useState<Session | null>(null)
  const [workspace, setWorkspace] = useState<Workspace | null>(null)
  const [project, setProject] = useState("")
  const [draft, setDraft] = useState<Draft | null>(null)
  const [past, setPast] = useState<Draft[]>([])
  const [future, setFuture] = useState<Draft[]>([])
  const [dirty, setDirty] = useState(false)
  const [offline, setOffline] = useState(!writable())
  const [progress, setProgress] = useState<Progress | null>(null)
  const [snapshots, setSnapshots] = useState<Record<string, Snapshot>>({})
  const [active, setActive] = useState<Snapshot | null>(null)
  const site = shareToken ? active?.site : info?.site
  useIdentity(site)
  const brand = site?.brand
  const [compare, setCompare] = useState<Snapshot | null>(null)
  const [selected, setSelected] = useState("")
  const [modal, open] = useState<Dialog>(null)
  const [busy, setBusy] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState("")
  const [news, notify] = useState("")
  const [page, setPage] = useState<Page>("plan")
  const current = useRef(0)
  const selection = useRef(0)
  const controller = useRef<AbortController | null>(null)
  const cache = useRef<Record<string, Snapshot>>({})
  const projectRef = useRef("")
  const attempt = useRef<{ body: string; key: string } | null>(null)
  const saving = useRef(false)
  const pendingRevision = useRef<{ fingerprint: string; id: string } | null>(null)
  const close = () => open(null)
  const projectInfo = info?.projects.find((p) => p.id === project)
  const viewer = projectInfo?.role === "viewer"
  const underlay = useSource(active?.plan, project, !!draft?.planIds.length && !shareToken)
  const pinned = draft?.furniture.items.some((item) => item.fixed) || false
  const selectedItem = draft?.furniture.items.find((i) => i.id === selected)
  const poses = draft ? positionsOf(draft.furniture.items, active?.positions || []) : []
  const load = async (id: string, space = project, force = false) => {
    if (cache.current[id] && !force) return cache.current[id]
    const view = await api<Snapshot>("/layouts/" + id, "GET", undefined, space)
    if (projectRef.current === space) {
      cache.current[id] = view
      setSnapshots({ ...cache.current })
    }
    return view
  }
  const refresh = async (space = project) => {
    const next = await api<Workspace>("/workspace", "GET", undefined, space)
    if (space === projectRef.current) setWorkspace(next)
  }
  const showError = (e: unknown) => setError(message(e))
  function revise(next: Draft, undo = true) {
    if (viewer) return
    if (undo && draft) {
      setPast((p) => [...p.slice(-39), draft])
      setFuture([])
    }
    setDirty(true)
    setDraft(next)
    if (busy) {
      current.current++
      controller.current?.abort()
      setBusy(false)
    }
    try {
      draftStore.setItem(keyFor(project), JSON.stringify({ next, at: Date.now(), layout: active?.id }))
    } catch {
      notify("Браузер не разрешил сохранить черновик.")
    }
  }
  function undo() {
    if (!draft || !past.length) return
    const prev = past.at(-1)!
    setPast((p) => p.slice(0, -1))
    setFuture((f) => [draft, ...f])
    revise(prev, false)
  }
  function redo() {
    if (!draft || !future.length) return
    setPast((p) => [...p, draft])
    setFuture((f) => f.slice(1))
    revise(future[0], false)
  }
  function move(id: string, position: Position) {
    if (!draft) return
    revise({
      ...draft,
      furniture: {
        ...draft.furniture,
        items: draft.furniture.items.map((i) => (i.id === id ? { ...i, fixed: position } : i)),
      },
    })
  }
  function pin(unpin = false) {
    if (!draft) return
    const release = unpin || draft.furniture.items.every((i) => i.fixed)
    if (!release && poses.length !== draft.furniture.items.length) {
      setError("Сначала найдите расстановку для всех предметов.")
      return
    }
    const items = draft.furniture.items.map((i) => {
      const position = poses.find((p) => p.itemId === i.id)
      return {
        ...i,
        fixed:
          release || !position
            ? null
            : { x: position.x, y: position.y, angle: position.angle, roomId: position.roomId },
      }
    })
    revise({ ...draft, furniture: { ...draft.furniture, items } })
    notify(release ? "Фиксация снята" : "Предметы закреплены. Можно менять размеры.")
  }
  async function collect(
    id: string,
    space: string,
    seq: number,
    signal: AbortSignal,
    resume?: Progress,
  ) {
    const until = Date.now() + 180000
    let choice: string | undefined
    const loaded = new Set<string>()
    while (seq === current.current) {
      if (Date.now() > until)
        throw new Error("Поиск продолжается. Результаты появятся в истории проекта.")
      const state =
        resume ?? (await api<Progress>("/searches/" + id, "GET", undefined, space, undefined, signal))
      resume = undefined
      if (seq !== current.current) return
      if (state.state === "failed" || state.state === "cancelled") {
        attempt.current = null
        tabStore.removeItem(viewKey(space))
        setProgress(state)
        throw new Error("Расчёт прерван. Повторите поиск.")
      }
      const first = !choice && state.results.length > 0
      if (first)
        choice = (state.results.find((r) => r.status === "verified") || state.results[0]).layoutId
      if (state.state === "complete" && tabStore.getItem(viewKey(space)) === "search:" + id) {
        if (choice) tabStore.setItem(viewKey(space), choice)
        else if (!state.query.city && state.query.rooms === null && !state.query.maxPrice)
          tabStore.removeItem(viewKey(space))
      }
      setProgress(state)
      if (first && choice) {
        const view = await load(choice, space, true)
        if (seq !== current.current) return
        loaded.add(choice)
        setActive((last) => (last?.searchId === id ? last : view))
      }
      const previews = state.results.slice(0, 12).filter((r) => !loaded.has(r.layoutId))
      for (const row of previews) loaded.add(row.layoutId)
      await Promise.all(previews.map((r) => load(r.layoutId, space)))
      if (state.state === "complete") {
        if (!choice) setActive(null)
        await refresh(space)
        return
      }
      await pause(state.total > 20 ? 400 : 180)
    }
  }
  async function run(next = draft, space = project, user = info, deep = false, initial = false) {
    if (!next || !user || user.projects.find((p) => p.id === space)?.role === "viewer") return
    if (!writable()) {
      setError("Нет сети. Черновик сохранён на устройстве.")
      return
    }
    const seq = ++current.current
    controller.current?.abort()
    const abort = new AbortController()
    controller.current = abort
    setBusy(true)
    setError("")
    setProgress(null)
    setSelected("")
    if (!initial) setPage("plan")
    try {
      let furniture = next.furniture
      if (!initial && (dirty || !workspace?.furniture.find((f) => f.id === furniture.id))) {
        const fingerprint = JSON.stringify([space, next.furniture])
        if (pendingRevision.current?.fingerprint !== fingerprint)
          pendingRevision.current = { fingerprint, id: uuid() }
        furniture = { ...next.furniture, id: pendingRevision.current.id, parentId: next.furniture.id }
        await api("/furniture", "POST", furniture, space, undefined, abort.signal)
      }
      const body = {
        catalogRevision: user.catalogRevision,
        furnitureRevision: furniture.id,
        route: next.route,
        preferences: Object.entries(next.preferences).map(([goal, weight]) => ({ goal, weight })),
        ...next.filters,
        city: next.filters.city.trim() || null,
        deep,
        planRevisions: next.planIds,
      }
      let quote: Quote | undefined
      if (body.planRevisions.length) {
        quote = await api<Quote>("/comparisons/quote", "POST", body, space, undefined, abort.signal)
        if (seq !== current.current) return
        if (quote.units) {
          if (!user.email || quote.credits < 1) {
            setDraft(next)
            await refresh(space)
            if (seq !== current.current) return
            setError(
              user.email
                ? "Для этого поиска нужно одно сравнение. Пополните пакет в профиле."
                : "Чтобы оплатить сравнение, войдите по почте. План сохранён в проекте.",
            )
            open("account")
            return
          }
          const accepted = await new Promise<boolean>((resolve) =>
            ask({
              quote: quote!,
              decide: (answer) => {
                ask(undefined)
                resolve(answer)
              },
            }),
          )
          if (!accepted || seq !== current.current) {
            if (seq === current.current) {
              setDraft({ ...next, furniture })
              await refresh(space)
            }
            return
          }
        }
      }
      const serialized = JSON.stringify(body)
      const key =
        attempt.current?.body === serialized ? attempt.current.key : (initial ? "welcome-" : "") + uuid()
      attempt.current = { body: serialized, key }
      const job = quote?.pending
        ? { id: quote.pending }
        : await api<Started>(
            "/searches",
            "POST",
            body,
            space,
            key,
            abort.signal,
            quote?.units ? (quote.operation ?? undefined) : undefined,
          )
      if (seq !== current.current) return
      pendingRevision.current = null
      setDraft({ ...next, furniture })
      setActive(null)
      setDirty(false)
      setPast([])
      setFuture([])
      tabStore.setItem(viewKey(space), "search:" + job.id)
      draftStore.removeItem(keyFor(space))
      await collect(job.id, space, seq, abort.signal)
      if (seq === current.current) attempt.current = null
    } catch (e) {
      if (
        !abort.signal.aborted &&
        e instanceof RequestError &&
        e.status === 409 &&
        e.current &&
        e.current !== user.catalogRevision
      ) {
        const latest = await api<Session>("/identity").catch(() => null)
        if (latest && latest.catalogRevision !== user.catalogRevision && seq === current.current) {
          setInfo(latest)
          setError("Планы в каталоге обновились. Повторите поиск с теми же параметрами.")
        } else showError(e)
      } else if (!abort.signal.aborted) showError(e)
    } finally {
      if (seq === current.current) setBusy(false)
    }
  }
  async function readView(id: string, space = project) {
    const seq = current.current
    const view = await load(id, space, true)
    if (projectRef.current !== space || seq !== current.current) return
    const group = await api<Progress>("/searches/" + view.searchId, "GET", undefined, space)
    if (projectRef.current !== space || seq !== current.current) return
    setActive(view)
    setPage("plan")
    setDraft({ ...draftFromSearch(view.furniture, group.query), route: view.route })
    setPast([])
    setFuture([])
    setDirty(false)
    setSelected("")
    tabStore.setItem(viewKey(space), id)
    setProgress(group)
    await Promise.all(group.results.slice(0, 12).map((row) => load(row.layoutId, space)))
  }
  async function showView(id: string) {
    close()
    const seq = ++current.current
    controller.current?.abort()
    setBusy(true)
    try {
      await readView(id)
      if (seq === current.current) draftStore.removeItem(keyFor(project))
    } catch (e) {
      showError(e)
    } finally {
      if (current.current === seq) setBusy(false)
    }
  }
  async function choose(id: string) {
    const seq = current.current
    const selected = ++selection.current
    try {
      const view = await load(id, project, true)
      if (seq !== current.current || selected !== selection.current || project !== projectRef.current)
        return
      setActive(view)
      setPage("plan")
      tabStore.setItem(viewKey(project), id)
    } catch (e) {
      if (seq === current.current && selected === selection.current) showError(e)
    }
  }
  async function compareWith(id: string) {
    try {
      setCompare(await load(id, project, true))
      open("compare")
    } catch (e) {
      showError(e)
    }
  }
  async function restoreSearch(id: string, space: string, work: Workspace, seq: number) {
    const abort = new AbortController()
    controller.current = abort
    setBusy(true)
    try {
      const group = await api<Progress>(
        "/searches/" + id,
        "GET",
        undefined,
        space,
        undefined,
        abort.signal,
      )
      if (seq !== current.current) return true
      const furniture = work.furniture.find((item) => item.id === group.query.furnitureRevision)
      if (!furniture || group.state === "failed" || group.state === "cancelled") {
        tabStore.removeItem(viewKey(space))
        return false
      }
      setDraft(draftFromSearch(furniture, group.query))
      setDirty(false)
      await collect(id, space, seq, abort.signal, group)
      return true
    } catch (e) {
      if (abort.signal.aborted || seq !== current.current) return true
      if (e instanceof RequestError && [403, 404, 410].includes(e.status)) {
        tabStore.removeItem(viewKey(space))
        return false
      }
      throw e
    } finally {
      if (seq === current.current) setBusy(false)
    }
  }
  async function bootstrap(requested?: string) {
    const seq = ++current.current
    controller.current?.abort()
    setError("")
    setBusy(false)
    if (shareToken) {
      const result = await api<Snapshot>("/shared", "POST", { token: shareToken })
      setActive(result)
      setDraft(draftOf(result.furniture))
      return
    }
    let user: Session
    const frame = await frameSession()
    if (frame) {
      user = frame.session
    } else if (loginToken && !info) {
      history.replaceState(null, "", location.pathname + location.search)
      user = await api<Session>("/auth/verify", "POST", { token: loginToken })
      notify("Вы вошли в " + (user.site?.brand.title || "SpaceFit"))
    } else user = await api<Session>(sessionUrl, "POST")
    if (!user.projects.length) {
      await api("/projects", "POST", { name: "Мой проект" })
      user = await api<Session>(sessionUrl, "POST")
    }
    if (seq !== current.current) return
    setInfo(user)
    if (user.staffInvited && !info) open("account")
    if (paymentReturn && !info) {
      history.replaceState(null, "", location.pathname + location.search)
      open("account")
    }
    const preferred = requested || tabStore.getItem("spacefit-project")
    const projectId = (user.projects.find((p) => p.id === preferred) || user.projects[0]).id
    tabStore.setItem("spacefit-project", projectId)
    projectRef.current = projectId
    setProject(projectId)
    if (embedded) announce("ready")
    if (user.variant === "standard") return
    cache.current = {}
    setSnapshots({})
    setProgress(null)
    setActive(null)
    setSelected("")
    setPast([])
    setFuture([])
    const work = await api<Workspace>("/workspace", "GET", undefined, projectId)
    if (seq !== current.current) return
    setWorkspace(work)
    const restored = draftStore.getItem(keyFor(projectId))
    const local = restored ? readDraft(restored) : null
    if (!local && restored) draftStore.removeItem(keyFor(projectId))
    const viewId = local?.layout || tabStore.getItem(viewKey(projectId))
    const searchId = viewId?.match(/^search:([a-zA-Z0-9_-]{1,80})$/)?.[1]
    if (!local && searchId && (await restoreSearch(searchId, projectId, work, seq))) return
    const recent =
      work.layouts.find((l) => l.id === viewId) ||
      work.layouts.find((l) => l.searchId === work.layouts[0]?.searchId && l.status === "verified") ||
      work.layouts[0]
    const start = draftOf(work.furniture[0], user.site, embedded)
    if (recent) await readView(recent.id, projectId)
    else {
      setDraft(start)
      setDirty(false)
    }
    if (seq !== current.current) return
    if (local) {
      setDraft(local.next)
      setDirty(true)
      notify("Черновик восстановлен на этом устройстве")
    } else if (!recent) await run(start, projectId, user, false, true)
  }
  useEffect(() => {
    void bootstrap().catch(showError)
    const followLink = () => {
      if (embedded) return
      const next = new URLSearchParams(location.hash.slice(1))
      if (next.get("login") || next.has("payment") || next.get("share") !== shareToken) location.reload()
    }
    window.addEventListener("hashchange", followLink)
    const sync = () => setOffline(!writable())
    window.addEventListener("online", sync)
    window.addEventListener("offline", sync)
    return () => {
      window.removeEventListener("hashchange", followLink)
      window.removeEventListener("online", sync)
      window.removeEventListener("offline", sync)
      controller.current?.abort()
    }
  }, [])
  useEffect(() => {
    if (!news) return
    const timer = setTimeout(() => notify(""), 4000)
    return () => clearTimeout(timer)
  }, [news])
  async function refreshListing() {
    if (!active?.units.length || busy || shareToken || !project || !writable()) return
    const seq = current.current
    const [view, group] = await Promise.all([
      load(active.id, project, true),
      api<Progress>("/searches/" + active.searchId, "GET", undefined, project),
    ])
    if (seq !== current.current) return
    setActive((last) => (last?.id === view.id ? view : last))
    setProgress((last) => (last?.id === group.id ? group : last))
  }
  useEffect(() => {
    if (!active?.units.length || busy || shareToken || modal || !project) return
    const update = () => {
      if (!document.hidden) void refreshListing().catch(showError)
    }
    document.addEventListener("visibilitychange", update)
    const timer = setInterval(update, 30000)
    return () => {
      document.removeEventListener("visibilitychange", update)
      clearInterval(timer)
    }
  }, [active?.id, active?.units.length, busy, modal, project])
  async function replacement(id: string) {
    const seq = ++current.current
    controller.current?.abort()
    const abort = new AbortController()
    controller.current = abort
    setBusy(true)
    try {
      const latest = await api<Session>("/identity")
      if (seq !== current.current) return
      tabStore.setItem(viewKey(project), "search:" + id)
      setInfo(latest)
      await collect(id, project, seq, abort.signal)
    } catch (e) {
      if (!abort.signal.aborted) showError(e)
    } finally {
      if (seq === current.current) setBusy(false)
    }
  }
  async function exportPDF() {
    if (!active || saving.current) return
    saving.current = true
    setExporting(true)
    try {
      const job = await api<Job>("/layouts/" + active.id + "/exports", "POST", undefined, project)
      await waitJob(job.id, project)
      const blob = await api<Blob>("/exports/" + job.id, "GET", undefined, project)
      download(
        blob,
        (brand?.title || "SpaceFit").replace(/[^\p{L}\p{N}_-]+/gu, "-") + "-" + active.plan.id + ".pdf",
      )
      notify("Отчёт PDF готов")
    } catch (error) {
      showError(error)
    } finally {
      saving.current = false
      setExporting(false)
      close()
    }
  }
  function privateSearch(ids: string[]) {
    if (!draft) return
    close()
    void run({ ...draft, planIds: ids })
  }
  function handleLogin() {
    open("account")
  }
  const top = (
    <header className="top">
      <Wordmark site={site} embedded={embedded} />
      {!shareToken && !embedded && (
        <>
          <nav>
            <button
              className="nav-active"
              onClick={() => {
                close()
                setPage("plan")
              }}
            >
              <LayoutGrid />
              Подбор квартир
            </button>
            <button
              onClick={() => {
                void refresh().catch(showError)
                open("projects")
              }}
            >
              <Folder />
              Мои проекты
            </button>
          </nav>
          <div className="top-end">
            {info?.role && (
              <button
                className="account staff-entry"
                aria-label="Кабинет"
                title="Кабинет"
                onClick={() => open("staff")}
              >
                <Building2 size={17} />
                <span>Кабинет</span>
              </button>
            )}
            {!viewer && (
              <IconButton label="Мои просмотры" onClick={() => open("visits")}>
                <CalendarDays />
              </IconButton>
            )}
            <IconButton label="Помощь" onClick={() => open("help")}>
              <CircleHelp />
            </IconButton>
            <button className="account" aria-label={info?.email || "Войти"} onClick={handleLogin}>
              <UserRound size={17} />
              <span>{info?.email || "Войти"}</span>
            </button>
          </div>
        </>
      )}
      {embedded && (
        <>
          <span className="widget-title">
            {brand?.subtitle || (info?.name !== brand?.title && info?.name)}
          </span>
          <div className="top-end">
            <IconButton label="Мои просмотры" onClick={() => open("visits")}>
              <CalendarDays />
            </IconButton>
            <IconButton label="Помощь" onClick={() => open("help")}>
              <CircleHelp />
            </IconButton>
          </div>
        </>
      )}
      {shareToken && <span className="top-end small">Только просмотр</span>}
    </header>
  )
  const alert = error ? (
    <div className="error-banner" role="alert">
      <span>{error}</span>
      <button
        className="link"
        onClick={() => {
          if (!draft) location.reload()
          else void run()
        }}
      >
        Повторить
      </button>
      <IconButton label="Закрыть сообщение" onClick={() => setError("")}>
        <X />
      </IconButton>
    </div>
  ) : null
  if (shareToken && active)
    return (
      <>
        <Palette />
        {top}
        <main className="shared">
          <h1>{active.plan.title}</h1>
          <PlanEditor
            items={active.furniture.items}
            positions={active.positions}
            result={active}
            plan={active.plan}
          />
          <div className="shared-summary">
            <strong>
              {active.stale
                ? "Архивная версия"
                : active.status === "verified"
                  ? "Проход подтверждён"
                  : "Подтверждения нет"}
            </strong>
            {active.violations.map((v) => (
              <p key={v.message}>{v.message}</p>
            ))}
            <Notice />
            <CompanyLinks brand={brand} />
          </div>
        </main>
      </>
    )
  if (info?.variant === "standard" && project) return <Ordinary user={info} project={project} />
  if (!draft || !info || !workspace)
    return (
      <>
        <Palette />
        {info && top}
        <div className="app-loading">{alert || <Busy text="Открываем проект" />}</div>
      </>
    )
  const emptyCatalog =
    !busy &&
    !active &&
    !draft.planIds.length &&
    progress?.state === "complete" &&
    !progress.total &&
    !progress.query.city &&
    progress.query.rooms === null &&
    !progress.query.maxPrice
  const canPublish = emptyCatalog && info.role === "admin" && !embedded
  const personalStart = emptyCatalog && !embedded && !viewer && !canPublish
  const previous = active
    ? workspace.layouts.find((r) => r.planId === active.plan.id && r.id !== active.id)
    : undefined
  return (
    <>
      <Palette />
      {top}
      {alert}
      {offline && <div className="offline">Нет подключения. Правки сохранятся на устройстве.</div>}
      {news && (
        <div className="toast" role="status">
          <Check size={18} />
          {news}
        </div>
      )}
      <main className={"workspace page-" + page}>
        <FurniturePanel
          plan={active?.plan}
          draft={draft}
          busy={busy}
          dirty={dirty}
          viewer={viewer}
          edit={revise}
          search={() => void run()}
          pin={() => pin()}
          pick={setSelected}
        />
        <section className="studio">
          <header className="studio-header">
            <div className="title-wrap">
              <h1>{active?.plan.title || "Планировка"}</h1>
              <div className="subtitle">
                {active?.units[0]?.building ||
                  (draft.planIds.length || active ? "Личный проект" : "Подбор по мебели")}
                {active?.units.length ? (
                  <>
                    <span className="dot" />{" "}
                    <button className="link" onClick={() => open("details")}>
                      Квартиры <ChevronRight size={14} />
                    </button>
                  </>
                ) : null}
              </div>
            </div>
            <div className="studio-tools">
              <IconButton label="Отменить правку" disabled={!past.length} onClick={undo}>
                <Undo2 />
              </IconButton>
              <IconButton label="Повторить правку" disabled={!future.length} onClick={redo}>
                <Redo2 />
              </IconButton>
              <i />
              {!!draft.planIds.length && active && !viewer && (
                <IconButton
                  label="Редактировать стены"
                  disabled={!!active.plan.calibration && !underlay.source}
                  onClick={() => open("editPlan")}
                >
                  <PencilRuler />
                </IconButton>
              )}
              {!embedded && (
                <>
                  <IconButton label="История версий" onClick={() => open("projects")}>
                    <History />
                  </IconButton>
                  <IconButton
                    label="Поделиться"
                    disabled={!active || dirty || viewer}
                    onClick={() => open("share")}
                  >
                    <Share2 />
                  </IconButton>
                </>
              )}
              <button
                className="pdf secondary"
                aria-label="Скачать PDF"
                disabled={!active || dirty || exporting}
                onClick={() => open("export")}
              >
                <Download size={17} />
                <span>PDF</span>
              </button>
            </div>
          </header>
          <div className="canvas-wrap">
            {underlay.error && (
              <p role="alert" className="error-banner">
                Исходник не открылся. {underlay.error}
              </p>
            )}
            {active ? (
              <PlanEditor
                key={active.plan.id}
                source={underlay.layer}
                plan={active.plan}
                result={active}
                positions={active.positions}
                items={draft.furniture.items}
                selected={selected}
                onPlace={viewer ? undefined : move}
                onSelect={setSelected}
                dirty={dirty || active.stale}
              />
            ) : (
              <div className="board center">
                {busy ? (
                  <Busy text="Проверяем проходы" />
                ) : (
                  <div className={emptyCatalog ? "empty first-plan" : "empty"}>
                    {emptyCatalog ? (
                      <div className="first-plan-icon">
                        {personalStart ? <PencilRuler size={30} /> : <Building2 size={30} />}
                      </div>
                    ) : (
                      <Box />
                    )}
                    <h3>
                      {canPublish
                        ? "Подготовьте каталог квартир"
                        : personalStart
                          ? "Проверьте свой план"
                          : emptyCatalog
                            ? "Сейчас нет квартир в продаже"
                            : progress?.state === "complete" && !progress.total
                              ? "Нет планировок по выбранным условиям"
                              : "План не выбран"}
                    </h3>
                    <p>
                      {canPublish
                        ? "Добавьте квартиру в кабинете и опубликуйте проверенную планировку. Здесь появится результат подбора."
                        : personalStart
                          ? "Укажите размеры комнаты и дверных проёмов. Мы подберём расстановку мебели и проверим ширину прохода."
                          : emptyCatalog
                            ? "Вернитесь позже или свяжитесь с отделом продаж."
                            : embedded
                              ? "Измените условия или проверьте доступность квартир позже."
                              : "Измените условия поиска или проверьте собственную планировку."}
                    </p>
                    {canPublish ? (
                      <button className="primary" onClick={() => open("staff")}>
                        <Building2 size={17} />
                        Настроить каталог
                      </button>
                    ) : personalStart ? (
                      <div className="first-actions">
                        <button className="primary" onClick={() => open("manualPlan")}>
                          <PencilRuler size={17} />
                          Ввести размеры вручную
                        </button>
                        <button className="secondary" onClick={() => open("upload")}>
                          <FileUp size={17} />
                          Загрузить план
                        </button>
                      </div>
                    ) : !embedded && !viewer ? (
                      <button className="primary" onClick={() => open("upload")}>
                        <PencilRuler size={17} />
                        Добавить свою планировку
                      </button>
                    ) : (
                      <button className="secondary" onClick={() => void run()}>
                        <RotateCw size={17} />
                        Повторить
                      </button>
                    )}
                    <CompanyLinks brand={brand} />
                  </div>
                )}
              </div>
            )}
            <div className="board-top">
              {!embedded && !emptyCatalog && (
                <button className="secondary upload" disabled={viewer} onClick={() => open("upload")}>
                  <FileUp size={17} />
                  Загрузить план
                </button>
              )}
              {progress?.replacementId && active?.stale && !dirty && (
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() => void replacement(progress.replacementId!)}
                >
                  Новый расчёт
                </button>
              )}
              {previous && active && !dirty && !active.stale && (
                <button className="secondary" onClick={() => void compareWith(previous.id)}>
                  <ArrowLeftRight size={16} />
                  Сравнить версии
                </button>
              )}
            </div>
          </div>
          {active && (
            <div className="studio-bottom">
              <ClearanceCard
                view={active}
                dirty={dirty}
                pinned={pinned}
                busy={busy}
                onRetry={() => void run(draft, project, info, active.status === "unresolved")}
                onUnpin={() => pin(true)}
              />
              <button className="disclaimer" onClick={() => open("limitations")}>
                Что учтено в расчёте? <CircleHelp size={13} />
              </button>
            </div>
          )}
        </section>
        <SearchResults
          progress={progress}
          emptyCatalog={emptyCatalog}
          snapshots={snapshots}
          selected={active || undefined}
          filters={draft.filters}
          changeFilters={(filters) => void run({ ...draft, filters, planIds: [] })}
          choose={(id) => void choose(id)}
          compare={(id) => void compareWith(id)}
          details={() => open("details")}
          privateMode={!!draft.planIds.length}
          busy={busy}
          dirty={dirty}
          viewer={viewer}
        />
      </main>
      <nav className="mobile-tabs">
        <button aria-pressed={page === "settings"} onClick={() => setPage("settings")}>
          <PencilRuler />
          Мебель
        </button>
        <button aria-pressed={page === "plan"} onClick={() => setPage("plan")}>
          <LayoutGrid />
          План
        </button>
        <button aria-pressed={page === "results"} onClick={() => setPage("results")}>
          <Box />
          Варианты {progress?.results.length || ""}
        </button>
        {embedded ? (
          <button onClick={() => open("visits")}>
            <CalendarDays />
            Просмотры
          </button>
        ) : (
          <button onClick={() => open("projects")}>
            <Folder />
            Проекты
          </button>
        )}
      </nav>
      {selectedItem && (
        <Detail
          item={selectedItem}
          viewer={viewer}
          pos={poses.find((p) => p.itemId === selected)}
          plan={active?.plan}
          canRemove={draft.furniture.items.length > 1}
          close={() => setSelected("")}
          submit={(item, duplicate) => {
            const items =
              duplicate && item
                ? [...draft.furniture.items, item]
                : item
                  ? draft.furniture.items.map((i) => (i.id === item.id ? item : i))
                  : draft.furniture.items.filter((i) => i.id !== selected)
            revise({ ...draft, furniture: { ...draft.furniture, items } })
            setSelected("")
          }}
        />
      )}
      {approval && <ApproveComparison approval={approval} />}
      {modal === "staff" && info.role && (
        <Staff
          user={info}
          update={setInfo}
          close={() => {
            close()
            void refreshListing().catch(showError)
            void refresh().catch(showError)
          }}
        />
      )}
      {modal === "account" && (
        <Profile
          info={info}
          joined={(user) => {
            setInfo(user)
            open("staff")
          }}
          keepDraft={dirty || info.projects.some((p) => Boolean(draftStore.getItem(keyFor(p.id))))}
          onClose={close}
          logout={async () => {
            try {
              await api("/session", "DELETE")
              for (const p of info.projects) draftStore.removeItem(keyFor(p.id))
              location.reload()
            } catch (e) {
              close()
              showError(e)
            }
          }}
        />
      )}
      {modal === "details" && active && (
        <Modal title="Доступные квартиры" onClose={close}>
          {dirty && <p className="note">Чтобы передать изменения, сначала повторите поиск.</p>}
          <ApartmentList
            view={active}
            choose={
              viewer || dirty || active.stale
                ? undefined
                : (id) => {
                    pickUnit(active.units.find((unit) => unit.id === id))
                    open("visit")
                  }
            }
          />
        </Modal>
      )}
      {modal === "visit" && active && appointment && (
        <Visit
          user={info}
          project={project}
          unit={appointment}
          layoutId={active.id}
          close={() => {
            close()
            void refreshListing().catch(showError)
          }}
        />
      )}
      {modal === "visits" && <Visits project={project} close={close} />}
      {modal === "share" && active && (
        <Share project={project} view={active} workspace={workspace} refresh={refresh} close={close} />
      )}
      {modal === "compare" && compare && active && (
        <Compare one={active} two={compare} close={close} choose={(id) => void showView(id)} />
      )}
      {modal === "projects" && (
        <Projects
          info={info}
          project={project}
          workspace={workspace}
          view={active}
          close={close}
          open={(id) => void showView(id)}
          compare={(id) => void compareWith(id)}
          change={bootstrap}
          login={handleLogin}
          refresh={refresh}
          load={(id) => {
            const furniture = workspace.furniture.find((f) => f.id === id)
            if (furniture) revise({ ...draft, furniture })
            close()
          }}
          plan={privateSearch}
        />
      )}
      {(modal === "upload" || modal === "editPlan" || modal === "manualPlan") && (
        <PlanImport
          manualStart={modal === "manualPlan"}
          recognition={!!info.recognitionEnabled}
          metadata={underlay.source}
          signedIn={!!info.email}
          owner={projectInfo?.role === "owner"}
          initial={modal === "editPlan" ? active?.plan : undefined}
          workspace={workspace}
          project={project}
          close={() => {
            void refresh().catch(showError)
            close()
          }}
          saved={(id) => privateSearch([id])}
        />
      )}
      {modal === "export" && (
        <Modal title="Скачать отчёт" onClose={close}>
          <div className="form">
            <p>В PDF войдут схема, мебель, проходы, допуски и дата расчёта.</p>
            <Notice />
            <button className="primary" disabled={exporting} onClick={exportPDF}>
              {exporting ? (
                <Busy text="Готовим отчёт" />
              ) : (
                <>
                  <Download size={18} />
                  Скачать PDF
                </>
              )}
            </button>
          </div>
        </Modal>
      )}
      {(modal === "help" || modal === "limitations") && (
        <Modal
          title={
            modal === "help" ? "Как пользоваться " + (brand?.title || "SpaceFit") : "Границы расчёта"
          }
          onClose={close}
        >
          <div className="form">
            {brand?.subtitle && <strong>{brand.subtitle}</strong>}
            <CompanyLinks brand={brand} />
            <p>
              Выберите предмет, введите размеры в сантиметрах и задайте минимальную ширину прохода.
              Штриховка перед столом резервирует место для стула.
            </p>
            <p>
              Закрепите расстановку перед изменением глубины дивана. Снятие фиксации позволит решателю
              искать другие позиции. Нажмите на предмет или выберите его клавишей Tab и передвигайте
              стрелками.
            </p>
            <p>
              Зелёный пунктир — проверенный маршрут. Запас рассчитывается с допуском с обеих сторон.
              Номинальная ширина может оказаться больше гарантированной.
            </p>
            <Notice />
            <button className="secondary" onClick={close}>
              <ArrowLeft size={17} />К плану
            </button>
          </div>
        </Modal>
      )}
    </>
  )
}

createRoot(document.getElementById("root")!).render(<App />)
