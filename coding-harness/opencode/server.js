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

const types = ["session.execution.started", ...Object.keys(outcomes),
  "session.renamed", "permission.asked", "permission.replied"]

// One workspace window can have several simultaneous turns. Keep reporting
// until all finish, with pending approvals and adverse outcomes taking priority.
export function observe(ctx, path) {
  const active = new Map()
  let visible = new Set()
  let result
  let reported
  let pending = Promise.resolve()

  async function publish() {
    const turns = [...active.values()]
    const turn = turns.find(t => t.approvals.size) ?? turns[0] ?? result
    if (!turn) return
    const state = turns.length ? (turn.approvals.size ? "waiting" : "working") : turn.state
    const { id, title } = turn
    if (reported?.id === id && reported.state === state && reported.title === title) return
    if (reported?.id !== id) {
      await send(path, id, "start", title)
      if (state !== "working") await send(path, id, state, title)
    } else {
      await send(path, id, state, title)
    }
    reported = turns.length ? { id, state, title } : undefined
    if (!turns.length) result = undefined
  }

  function finish(turn, state) {
    active.delete(turn.id)
    const priority = { complete: 1, stopped: 2, failed: 3 }
    if (!result || priority[state] >= priority[result.state]) result = { ...turn, state }
  }

  async function sync(id) {
    const info = await ctx.client.session.get({ sessionID: id })
    if (info.parentID) return
    const turn = active.get(id)
    if (info.time.busy > (info.time.idle ?? -1)) {
      const requests = await ctx.client.permission.list({ sessionID: id })
      active.set(id, { id, title: info.title, approvals: new Set(requests.map(r => r.id)) })
    } else if (turn) {
      turn.title = info.title
      finish(turn, outcomes["session.execution." + info.outcome] ?? "stopped")
    }
    await publish()
  }

  async function event({ type, data }) {
    const id = data.sessionID
    const turn = active.get(id)
    if (type === "session.execution.started") {
      if (turn) return
      const info = ctx.data.session.get(id) ?? await ctx.client.session.get({ sessionID: id })
      if (info.parentID) return
      active.set(id, { id, title: info.title, approvals: new Set() })
    } else if (turn) {
      if (outcomes[type]) finish(turn, outcomes[type])
      if (type === "permission.asked") turn.approvals.add(data.id)
      if (type === "permission.replied") turn.approvals.delete(data.requestID)
      if (type === "session.renamed") turn.title = data.title
    }
    await publish()
  }

  // Reconcile missed events before applying newer ones from the same stream.
  function enqueue(work) {
    pending = pending.then(work).catch(() => {})
    return pending
  }
  const close = ctx.data.listen(({ details }) => {
    if (details.type === "server.connected") {
      for (const id of new Set([...visible, ...active.keys()])) enqueue(() => sync(id))
    } else if (types.includes(details.type)) {
      if (details.type === "session.execution.started" && !visible.has(details.data.sessionID)) return
      enqueue(() => event(details))
    }
    return pending
  })
  return {
    close,
    open(ids) {
      const next = new Set(ids)
      for (const id of next) {
        if (!visible.has(id)) enqueue(() => sync(id))
      }
      visible = next
      return pending
    },
  }
}

async function standalone(ctx, path, signal) {
  const approvals = new Set()
  let session
  for await (const { type, data } of ctx.event.subscribe({ types, signal })) {
    if (type === "session.execution.started") {
      const info = await ctx.session.get({ sessionID: data.sessionID }).catch(() => null)
      if (!info || info.parentID) continue
      approvals.clear()
      session = data.sessionID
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
}

export default {
  id: "atowm",
  setup(ctx) {
    const path = process.env.ATOWM_AGENT_HOOK
    if (!path) return
    const controller = new AbortController()
    standalone(ctx, path, controller.signal).catch(() => {})
    return () => controller.abort()
  },
}
