;(() => {
  const script = document.currentScript
  const { org, complex, height } = script.dataset
  const endpoint = new URL(script.src).origin
  const valid = (value) => value && /^[a-zA-Z0-9_-]{1,80}$/.test(value)
  if (endpoint === location.origin || !valid(org) || !valid(complex))
    throw Error("Проверьте домен, организацию и код жилого комплекса")
  const frame = document.createElement("iframe")
  frame.title = "Подбор квартир"
  frame.width = "100%"
  frame.height = String(Math.max(640, Math.min(1440, Number(height) || 820)))
  frame.style.border = "0"
  frame.referrerPolicy = "no-referrer"
  frame.sandbox = "allow-scripts allow-same-origin allow-forms allow-downloads allow-popups"
  const url = new URL("/embed/" + org + "/" + complex, endpoint)
  url.searchParams.set("parent", location.origin)
  frame.src = url.href
  const visitor = (mode) => {
    if (script.dataset.pilot === "off" || (mode !== "enroll" && mode !== "resume")) return null
    const key = "spacefit-visitor-" + org + "-" + complex
    try {
      const previous = localStorage.getItem(key)
      if (
        previous &&
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(previous)
      )
        return previous
      if (mode === "resume") return null
      const next = crypto.randomUUID()
      localStorage.setItem(key, next)
      return next
    } catch {
      return null
    }
  }
  const receive = (event) => {
    if (event.source !== frame.contentWindow || event.origin !== endpoint || event.data?.version !== 1)
      return
    const { type, unitId } = event.data
    if (type === "spacefit:hello") {
      frame.contentWindow.postMessage(
        { type: "spacefit:init", version: 1, visitor: visitor(event.data.pilot) },
        endpoint,
      )
      return
    }
    const detail = { version: 1 }
    if (type === "spacefit:selected" && valid(unitId)) detail.unitId = unitId
    else if (type !== "spacefit:ready" && type !== "spacefit:submitted") return
    frame.dispatchEvent(new CustomEvent(type, { detail, bubbles: true }))
  }
  window.addEventListener("message", receive)
  script.after(frame)
  const observer = new MutationObserver(() => {
    if (!frame.isConnected) {
      observer.disconnect()
      window.removeEventListener("message", receive)
    }
  })
  observer.observe(document.documentElement, { childList: true, subtree: true })
})()
