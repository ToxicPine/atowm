// Use the standalone server locally and the TUI client for an SSH backend.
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

async function observe(ctx, path, signal) {
  const types = ["session.execution.started", ...Object.keys(outcomes),
    "session.renamed", "permission.asked", "permission.replied"]
  const approvals = new Set()
  let session
  for await (const { type, data } of ctx.event.subscribe({ types, signal })) {
    if (type === "session.execution.started") {
      const info = await ctx.session.get({ sessionID: data.sessionID }).catch(() => null)
      if (!info || info.parentID) continue
      approvals.clear()
      session = data.sessionID
      await send(path, session, "start", info.title)
    } else if (session && session === data.sessionID) {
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
    observe(ctx.client ?? ctx, path, controller.signal).catch(() => {})
    return () => controller.abort()
  },
}
