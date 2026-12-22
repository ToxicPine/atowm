// Interactive windows observe their own TUI. Subcommands use a standalone server.
import { createConnection } from "node:net"

const outcomes = {
  "session.execution.succeeded": "complete",
  "session.execution.failed": "failed",
  "session.execution.interrupted": "stopped",
}

function send(path, session, state, title) {
  return new Promise(resolve => {
    const socket = createConnection(path)
    socket.setTimeout(1000, () => socket.destroy())
    socket.on("error", () => {}).on("close", resolve)
    socket.end(JSON.stringify([session, state, Array.from(title ?? "").slice(0, 160).join("")]) + "\n")
  })
}

function observe(ctx, path) {
  const api = ctx.client ?? ctx
  const types = ["session.execution.started", ...Object.keys(outcomes),
    "session.renamed", "permission.asked", "permission.replied"]
  const approvals = new Set()
  let session

  async function sync() {
    const sessionID = session ?? ctx.ui.router.current().sessionID
    if (!sessionID) return
    const info = await api.session.get({ sessionID })
    if (info.parentID) return
    if (info.time.busy > (info.time.idle ?? -1)) {
      const pending = await api.permission.list({ sessionID })
      approvals.clear()
      for (const request of pending) approvals.add(request.id)
      if (!session) await send(path, sessionID, "start", info.title)
      session = sessionID
      await send(path, session, approvals.size ? "waiting" : "working", info.title)
    } else if (session) {
      await send(path, session, outcomes["session.execution." + info.outcome] ?? "stopped", info.title)
      session = undefined
    }
  }

  async function event({ type, data }) {
    if (type === "session.execution.started") {
      const sessionID = data.sessionID
      if (ctx.ui && ctx.ui.router.current().sessionID !== sessionID) return
      const info = ctx.data?.session?.get(sessionID) ?? await api.session.get({ sessionID })
      if (info.parentID) return
      approvals.clear()
      session = sessionID
      await send(path, session, "start", info.title)
    } else if (session && session === data?.sessionID) {
      if (outcomes[type]) {
        await send(path, session, outcomes[type])
        session = undefined
      } else {
        if (type === "permission.asked") approvals.add(data.id)
        if (type === "permission.replied") approvals.delete(data.requestID)
        await send(path, session, approvals.size ? "waiting" : "working", data.title)
      }
    }
  }

  if (ctx.ui) {
    // The native TUI reconnects its stream. Reconcile events missed offline
    // before applying newer events from the same subscription.
    let pending = sync().catch(() => {})
    return ctx.data.listen(({ details }) => {
      if (details.type === "server.connected") pending = pending.then(sync).catch(() => {})
      else if (types.includes(details.type)) pending = pending.then(() => event(details)).catch(() => {})
    })
  }
  const controller = new AbortController()
  async function subscribe() {
    for await (const item of api.event.subscribe({ types, signal: controller.signal })) {
      await event(item).catch(() => {})
    }
  }
  subscribe().catch(() => {})
  return () => controller.abort()
}

export default {
  id: "atowm",
  setup(ctx) {
    const path = process.env.ATOWM_AGENT_HOOK
    if (path) return observe(ctx, path)
  },
}
