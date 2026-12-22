import assert from "node:assert/strict"
import { once } from "node:events"
import { createServer } from "node:net"
import { test } from "node:test"

const { default: plugin } = await import(process.argv[2])

test("OpenCode 2 tracks a resumed session through parallel approvals and interruption", { timeout: 5000 }, async t => {
  const reports = []
  const server = createServer(socket => {
    let line = ""
    socket.on("data", chunk => { line += chunk })
    socket.on("end", () => {
      reports.push(JSON.parse(line))
      if (reports.length === 6) server.emit("done")
    })
  })
  t.after(() => server.close())
  process.env.ATOWM_AGENT_HOOK = process.cwd() + "/hook"
  server.listen(process.env.ATOWM_AGENT_HOOK)
  await once(server, "listening")
  const sessionID = "ses_main"
  async function* subscribe({ types }) {
    for (const [type, fields] of [
      ["session.execution.started", { sessionID: "ses_child" }],
      ["session.execution.started"],
      ["permission.asked", { id: "one" }],
      ["permission.asked", { id: "two" }],
      ["permission.replied", { requestID: "one" }],
      ["session.renamed", { title: "Review" }],
      ["session.execution.interrupted"],
    ]) {
      if (types.includes(type)) yield { type, data: { sessionID, ...fields } }
    }
  }
  const get = async ({ sessionID: id }) => id === sessionID ? { title: "Test" } : { parentID: sessionID }
  const cleanup = plugin.setup({ event: { subscribe }, session: { get } })
  t.after(cleanup)
  await once(server, "done")
  assert.deepEqual(reports, [
    [sessionID, "start", "Test"],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", "Review"],
    [sessionID, "stopped", ""],
  ])
})
