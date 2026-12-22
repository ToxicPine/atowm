import assert from "node:assert/strict"
import { once } from "node:events"
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises"
import { createServer } from "node:net"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { setTimeout as delay } from "node:timers/promises"
import { test } from "node:test"

const { Atowm } = await import(process.argv[2])

test("OpenCode retries the current snapshot after an SSH outage", { timeout: 12000 }, async t => {
  process.env.ATOWM_SOCKET = process.cwd() + "/forward"
  process.env.ATOWM_TOKEN = "remote"
  process.env.ATOWM_OPENCODE = "1"
  const server = createServer(socket => {
    socket.once("data", data => {
      socket.end("ok\n")
      server.emit("report", JSON.parse(data))
    })
  })
  t.after(() => server.close())
  const listen = async () => {
    server.listen(process.env.ATOWM_SOCKET)
    await once(server, "listening")
  }
  await listen()
  const plugin = await Atowm()
  const next = async () => (await once(server, "report"))[0]
  const event = (type, fields) => plugin.event({ event: { type, properties: { sessionID: "ses_main", ...fields } } })
  event("session.created", { info: { id: "ses_child", parentID: "ses_main" } })
  event("session.created", { info: { id: "ses_main", title: "Review" } })
  assert.equal((await next()).state, "idle")
  event("session.status", { status: { type: "busy" } })
  assert.equal((await next()).state, "working")
  // A live plugin refreshes an otherwise quiet turn after a reconnect.
  assert.equal((await next()).state, "working")
  for (const id of ["one", "two"]) {
    event("permission.asked", { id })
    assert.equal((await next()).approval, true)
  }
  event("permission.replied", { requestID: "one" })
  assert.equal((await next()).approval, true)
  await new Promise(resolve => server.close(resolve))
  event("session.idle")
  await delay(250)
  await listen()
  assert.deepEqual(await next(), { session: "ses_main", title: "Review", state: "complete", approval: false })
  await plugin.dispose()
})

async function localProject(t) {
  const folder = await mkdtemp(join(tmpdir(), "helper-"))
  const log = join(folder, "reports")
  const original = process.env.PATH
  process.env.PATH = folder
  process.env.ATOWM_SOCKET = "local"
  process.env.ATOWM_TOKEN = "local"
  process.env.ATOWM_TASK = "workspace"
  t.after(async () => {
    process.env.PATH = original
    await rm(folder, { recursive: true, force: true })
  })
  return { folder, log }
}

test("a failed helper is restarted with the latest snapshot", { timeout: 10000 }, async t => {
  const { folder, log } = await localProject(t)
  await writeFile(join(folder, "atowm-opencode"), `#!${process.execPath}
    const fs = require("node:fs")
    const log = ${JSON.stringify(log)}
    process.stdin.once("data", line => {
      const first = !fs.existsSync(log)
      const window = process.env.ATOWM_OPENCODE_WINDOW
      fs.appendFileSync(log, JSON.stringify({ window, report: JSON.parse(line) }) + "\\n")
      if (first) process.exit(1)
    })
  `, { mode: 0o700 })
  const plugin = await Atowm()
  t.after(() => plugin.dispose())
  plugin.event({ event: { type: "session.created", properties: { info: { id: "ses_main", title: "Test" } } } })
  plugin.event({ event: { type: "session.status", properties: { sessionID: "ses_main", status: { type: "busy" } } } })
  for (let attempt = 0; attempt < 150; attempt++) {
    const lines = (await readFile(log, "utf8").catch(() => "")).trim().split("\n")
    if (lines.length >= 2) {
      const first = JSON.parse(lines[0])
      assert.ok(first.window)
      assert.equal(first.report.state, "working")
      assert.deepEqual(JSON.parse(lines[1]), first)
      return
    }
    await delay(50)
  }
  assert.fail("Helper never received the replayed working state")
})

test("a standalone installation falls back to the ordinary controller CLI", async t => {
  const { folder, log } = await localProject(t)
  await writeFile(join(folder, "atowmctl"), `#!${process.execPath}
    const fs = require("node:fs")
    fs.appendFileSync(${JSON.stringify(log)}, process.argv[2] + "\\n")
  `, { mode: 0o700 })
  const plugin = await Atowm()
  plugin.event({ event: { type: "session.created", properties: { info: { id: "ses_main", title: "Test" } } } })
  plugin.event({ event: { type: "session.idle", properties: { sessionID: "ses_main" } } })
  await plugin.dispose()
  assert.deepEqual((await readFile(log, "utf8")).trim().split("\n"), ["lock", "idle", "ack", "title", "remember"])
})
