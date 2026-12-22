// OpenCode 1.19, one local top-level session per workspace.
import { execFile } from "node:child_process"
import { promisify } from "node:util"

const run = promisify(execFile)

export const Atowm = async () => {
  if (!process.env.ATOWM_SOCKET || !process.env.ATOWM_TOKEN) return {}

  let session, title, working = false
  let pending = Promise.resolve()
  function send(command, ...args) {
    pending = pending.then(() => run(command, args, { timeout: 4000 }))
      .catch(() => {}) // Closing the workspace can revoke its grant.
  }

  send("atowmctl", "lock")
  return {
    event({ event: { type, properties: p } }) {
      if (type === "session.created" || type === "session.updated") {
        if (p.info.parentID) return
        session ??= p.info.id
        const name = p.info.title?.trim()
        if (session !== p.info.id || !name || name.startsWith("New session - ") || name === title) return
        title = name
        send("atowmctl", "title", "--", title)
        send("atowm", "remember", "--", "kitty", "opencode", "--session", session)
        return
      }
      if (!session || p.sessionID !== session) return
      if (type === "permission.asked") {
        send("atowmctl", "attention", "--", "OpenCode needs your approval.")
      } else if (type === "permission.replied") {
        send("atowmctl", "ack")
      } else if (type === "session.status" && p.status.type === "busy" && !working) {
        working = true
        send("atowmctl", "working")
      } else if (type === "session.error" || (type === "session.idle" && working)) {
        working = false
        send("atowmctl", type === "session.error" ? "failed" : "complete")
      }
    },
    dispose: () => pending,
  }
}
