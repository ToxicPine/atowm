// Drive the example through the real atowmctl, including a lost SSH reply.
import assert from "node:assert/strict"
import { once } from "node:events"
import { mkdtempSync, rmSync } from "node:fs"
import { createServer } from "node:net"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { createInterface } from "node:readline"
import { test } from "node:test"

const { Atowm } = await import(process.argv[2])

test("OpenCode recovers the latest status without replaying a permission", { timeout: 15000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), "reports-"))
  process.env.ATOWM_SOCKET = join(dir, "broker")
  process.env.ATOWM_TOKEN = "remote"
  let drop = false
  const server = createServer(socket => {
    createInterface({ input: socket }).once("line", line => {
      const report = JSON.parse(line)
      if (drop) socket.destroy()
      else socket.end(JSON.stringify({ result: report.op === "share" ? "owner" : "Active" }) + "\n")
      server.emit("report", report)
    })
  })
  t.after(() => {
    server.close()
    rmSync(dir, { recursive: true, force: true })
  })
  server.listen(process.env.ATOWM_SOCKET)
  await once(server, "listening")
  const plugin = await Atowm()
  const next = async () => (await once(server, "report"))[0]
  const event = (type, fields) => plugin.event({ event: { type, properties: { sessionID: "main", ...fields } } })
  event("session.created", { info: { id: "child", parentID: "main" } })
  event("session.created", { info: { id: "main", title: "Review" } })
  assert.equal((await next()).state, "idle")
  assert.equal((await next()).op, "title")
  assert.deepEqual((await next()).command, ["opencode", "--session", "main"])
  event("session.status", { status: { type: "busy" } })
  assert.equal((await next()).state, "working")
  for (const id of ["one", "two"]) {
    event("permission.asked", { id })
    assert.match((await next()).value, /approval/)
  }
  event("permission.replied", { requestID: "one" })
  assert.match((await next()).value, /approval/)
  drop = true
  event("session.idle")
  assert.equal((await next()).state, "complete")
  drop = false
  assert.deepEqual(await next(), { token: "remote", op: "share", state: "complete", value: "" })
  await plugin.dispose()
})
