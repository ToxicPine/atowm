// OpenCode 1.19, one top-level session per terminal.
import { execFile } from "node:child_process"
import { promisify } from "node:util"

const run = promisify(execFile)
const ctl = (...args) => run("atowmctl", args, { timeout: 4000 })

export const Atowm = async () => {
  if (!process.env.ATOWM_SOCKET || !process.env.ATOWM_TOKEN) return {}

  const remote = process.env.ATOWM_TOKEN === "remote"
  const approvals = new Set()
  let session, title, saved, retry, state = "idle"
  let pending = Promise.resolve(), disposed = false, revision = 0

  // A zmx session can outlive the SSH forward. Send only the latest snapshot
  // after a failure, even when the last event before reconnect was completion.
  function publish() {
    clearTimeout(retry)
    const current = ++revision
    pending = pending.then(async () => {
      if (current !== revision) return
      const message = approvals.size ? "OpenCode needs your approval." : ""
      const { stdout } = await ctl("share", state, "--", message)
      if (stdout.trim() !== "owner" || !title || saved === title) return
      const name = title
      await ctl("title", "--", name)
      // Never replay a history write when its reply was lost.
      saved = name
      await ctl("remember", "--", ...(remote ? [] : ["kitty"]), "opencode", "--session", session)
    }).catch(error => {
      if (!remote || disposed || current !== revision) return
      if (error.stderr?.includes("Another application controls this workspace")) return
      retry = setTimeout(publish, 3000)
      retry.unref()
    })
  }

  return {
    event({ event: { type, properties: p } }) {
      if (type === "session.created" || type === "session.updated") {
        if (p.info.parentID) return
        session ??= p.info.id
        const name = p.info.title?.trim()
        if (session !== p.info.id || !name || name.startsWith("New session - ") || name === title) return
        title = name
      } else if (!session || p.sessionID !== session) {
        return
      } else if (type === "permission.asked") {
        approvals.add(p.id)
      } else if (type === "permission.replied") {
        approvals.delete(p.requestID)
      } else if (type === "session.status" && p.status.type === "busy" && state !== "working") {
        state = "working"
      } else if (type === "session.error" || (type === "session.idle" && state === "working")) {
        approvals.clear()
        state = type === "session.error" ? "failed" : "complete"
      } else {
        return
      }
      publish()
    },
    dispose() {
      disposed = true
      clearTimeout(retry)
      if (state === "working" || approvals.size) {
        approvals.clear()
        state = "stopped"
        publish()
      }
      return pending
    },
  }
}
