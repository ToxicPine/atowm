// OpenCode 1.19, one top-level session per process.
import { execFile, spawn } from "node:child_process"
import { randomUUID } from "node:crypto"
import { createConnection } from "node:net"
import { once } from "node:events"
import { promisify } from "node:util"

const run = promisify(execFile)
const ctl = (...args) => run("atowmctl", args, { timeout: 4000 })

async function forward(line) {
  const socket = createConnection(process.env.ATOWM_SOCKET)
  socket.setTimeout(3000, () => socket.destroy(new Error("Report timed out")))
  try {
    socket.write(line)
    let reply = ""
    for await (const chunk of socket) {
      reply += chunk
      if (reply.includes("\n")) break
    }
    if (reply.trim() !== "ok") throw new Error("Missing acknowledgement")
  } finally {
    socket.destroy()
  }
}

export const Atowm = async () => {
  if (!process.env.ATOWM_SOCKET || !process.env.ATOWM_TOKEN) return {}

  const remote = process.env.ATOWM_TOKEN === "remote"
  const forwarded = remote && process.env.ATOWM_OPENCODE === "1"
  // A helper can restart, and two windows can open the same conversation.
  const windowId = randomUUID()
  const approvals = new Set()
  let session, title = "", saved, retry, state = "idle"
  let pending = Promise.resolve(), disposed = false, revision = 0
  let helper, local = !remote && !!process.env.ATOWM_TASK

  function schedule(delay) {
    if (disposed || !session) return
    clearTimeout(retry)
    retry = setTimeout(publish, delay)
    retry.unref()
  }

  async function startHelper() {
    const child = spawn("atowm-opencode", ["--report"], {
      env: { ...process.env, ATOWM_OPENCODE_WINDOW: windowId },
      stdio: ["pipe", "ignore", "ignore"],
    })
    child.stdin.on("error", () => {}) // A closed pipe is handled by exit.
    try {
      await once(child, "spawn")
    } catch {
      // Standalone installations can still report with atowmctl.
      local = false
      return
    }
    helper = child
    child.once("exit", () => {
      helper = undefined
      schedule(3000)
    })
  }

  function publish() {
    clearTimeout(retry)
    const current = ++revision
    pending = pending.then(async () => {
      if (current !== revision) return
      const approval = approvals.size > 0
      const line = JSON.stringify({ session, title, state, approval }) + "\n"
      if (local && !helper) await startHelper()
      if (helper) {
        helper.stdin.write(line)
        return
      }
      if (forwarded) {
        await forward(line)
        // Renew only active reports. A dead zmx session cannot keep the
        // desktop busy forever, and reattaching restores the current state.
        if (current === revision && (state === "working" || approval)) schedule(5000)
        return
      }

      // An ordinary SSH shell has a private relay but no local workspace ID.
      await ctl("lock")
      await ctl(state)
      if (approval) await ctl("attention", "--", "OpenCode needs your approval.")
      else await ctl("ack")
      if (title && saved !== title) {
        saved = title
        await ctl("title", "--", title)
        await ctl("remember", "--", ...(remote ? [] : ["kitty"]), "opencode", "--session", session)
      }
    }).catch(() => {
      // Only the agent channel accepts idempotent snapshots. Never replay
      // individual controller commands after a lost SSH reply.
      if (forwarded && current === revision) schedule(3000)
    })
  }

  return {
    event({ event: { type, properties: p } }) {
      if (type === "session.created" || type === "session.updated") {
        if (p.info.parentID) return
        session ??= p.info.id
        const name = p.info.title?.trim()
        if (session !== p.info.id || !name || name.startsWith("New session - ") || name === title) return
        title = Array.from(name).slice(0, 160).join("")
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
    async dispose() {
      disposed = true
      clearTimeout(retry)
      if (state === "working" || approvals.size) {
        approvals.clear()
        state = "stopped"
        publish()
      }
      await pending
      helper?.stdin.end()
    },
  }
}
