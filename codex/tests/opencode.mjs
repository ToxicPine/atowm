import assert from "node:assert/strict"
import { once } from "node:events"
import { createServer } from "node:net"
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
  for (const id of ["one", "two"]) {
    event("permission.asked", { id })
    assert.equal((await next()).approval, true)
  }
  event("permission.replied", { requestID: "one" })
  assert.equal((await next()).approval, true)
  await new Promise(resolve => server.close(resolve))
  event("session.idle")
  await new Promise(resolve => setTimeout(resolve, 250))
  await listen()
  assert.deepEqual(await next(), { session: "ses_main", title: "Review", state: "complete", approval: false })
  await plugin.dispose()
})
