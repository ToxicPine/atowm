import assert from "node:assert/strict"
import { execFileSync, spawn } from "node:child_process"
import { once } from "node:events"
import { mkdtempDisposableSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { createConnection, createServer } from "node:net"
import { dirname } from "node:path"
import { createInterface } from "node:readline"
import { test } from "node:test"

const { default: plugin, observe } = await import(process.argv[2])

test("SSH windows reuse the service after EOF and select their own project", { timeout: 20000 }, async t => {
  using project = mkdtempDisposableSync(process.cwd() + "/project ' & ")
  const port = createServer().listen(0, "127.0.0.1")
  await once(port, "listening")
  const address = port.address()
  port.close()
  const home = mkdtempSync(process.cwd() + "/service-")
  const env = { HOME: home, PATH: process.env.PATH, OPENCODE_DISABLE_MODELS_FETCH: "1" }
  execFileSync("opencode", ["service", "set", "port", String(address.port)], { env })
  t.after(() => {
    execFileSync("opencode", ["service", "stop"], { env })
    rmSync(home, { recursive: true })
  })
  const connect = directory => execFileSync("sh", [dirname(process.argv[2]) + "/connect.sh"], {
    env, input: directory + "\n", encoding: "utf8",
  }).trimEnd().split("\n")
  const [, url, password] = connect(process.cwd())
  const headers = { Authorization: "Basic " + Buffer.from("opencode:" + password).toString("base64") }
  assert.equal((await fetch(url + "/api/location", { headers })).status, 200)
  const [directory, next] = connect(project.path)
  assert.equal(next, url)

  const forward = createServer(socket => {
    const service = createConnection(address.port, "127.0.0.1")
    socket.pipe(service).pipe(socket)
  }).listen("./service")
  t.after(() => forward.close())
  const proxy = spawn(process.execPath, [dirname(process.argv[2]) + "/proxy.mjs"])
  t.after(() => proxy.kill())
  const lines = createInterface({ input: proxy.stdout })
  proxy.stdin.write(JSON.stringify({ directory, password, token: "window", socketPath: "./service" }) + "\n")
  const [local] = await once(lines, "line")
  const probe = new URL("/api/fs/list", local)
  probe.searchParams.set("location[directory]", process.cwd())
  assert.equal((await fetch(probe)).status, 401)
  const response = await fetch(probe, {
    headers: { Authorization: "Basic " + Buffer.from("opencode:window").toString("base64") },
  })
  assert.equal((await response.json()).location.directory, project.path)
})

test("OpenCode keeps plugins from both the custom file and inline JSONC", () => {
  using dir = mkdtempDisposableSync(process.cwd() + "/config-")
  const file = dir.path + "/custom.json"
  writeFileSync(file, '{"plugins":["./from-file"]}')
  const config = execFileSync("atowm-opencode", ["debug", "config"], {
    encoding: "utf8",
    env: {
      ...process.env,
      OPENCODE_CONFIG: file,
      OPENCODE_CONFIG_CONTENT: '{ /* local */ "plugins": ["./inline",], }',
    },
  })
  const plugins = JSON.parse(config).flatMap(entry => entry.info?.plugins ?? [])
  assert.deepEqual(plugins, ["./from-file", "./inline", dirname(process.argv[2])])
})

async function collect(t, name) {
  const reports = []
  const server = createServer(socket => {
    let line = ""
    socket.on("data", chunk => { line += chunk })
    socket.on("end", () => {
      reports.push(JSON.parse(line))
      server.emit("report", reports.length)
    })
  })
  t.after(() => server.close())
  process.env.ATOWM_AGENT_HOOK = process.cwd() + "/" + name
  server.listen(process.env.ATOWM_AGENT_HOOK)
  await once(server, "listening")
  return { reports, server }
}

test("OpenCode 2 tracks a resumed session through parallel approvals and interruption", { timeout: 5000 }, async t => {
  const { reports, server } = await collect(t, "hook")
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
  while (reports.length < 6) await once(server, "report")
  assert.deepEqual(reports, [
    [sessionID, "start", "Test"],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", ""],
    [sessionID, "waiting", "Review"],
    [sessionID, "stopped", ""],
  ])
})

test("Opening a running tab recovers approvals and preserves its failure across other turns", { timeout: 5000 }, async t => {
  const { reports } = await collect(t, "tui-hook")
  const info = { title: "Review", time: { busy: 1 } }
  const build = { title: "Build", time: {} }
  let emit
  const observer = observe({
    data: {
      listen: fn => { emit = (type, sessionID) => fn({ details: { type, data: { sessionID } } }) },
      session: { get: () => ({ title: "Build" }) },
    },
    client: {
      session: { get: async ({ sessionID }) => sessionID === "ses_a" ? info : build },
      permission: { list: async ({ sessionID }) => sessionID === "ses_a" ? [{ id: "approval" }] : [] },
    },
  }, process.env.ATOWM_AGENT_HOOK)
  await observer.open(["ses_b"])
  await emit("session.execution.started", "ses_other")
  await observer.open(["ses_a", "ses_b"])
  build.time.busy = 1
  await emit("session.execution.started", "ses_b")
  info.time.idle = 2
  info.outcome = "failed"
  await emit("server.connected")
  assert.deepEqual(reports.at(-1), ["ses_b", "start", "Build"])
  await emit("session.execution.succeeded", "ses_b")
  assert.deepEqual(reports.slice(0, 2), [
    ["ses_a", "start", "Review"],
    ["ses_a", "waiting", "Review"],
  ])
  assert.deepEqual(reports.at(-1), ["ses_a", "failed", "Review"])
})
