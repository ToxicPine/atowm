// Keep one endpoint for the TUI while SSH replaces the underlying socket.
import { createServer, request } from "node:http"
import { createInterface } from "node:readline"
import { connect } from "node:net"

const basic = password => "Basic " + Buffer.from("opencode:" + password).toString("base64")
let endpoint
const server = createServer((req, res) => {
  if (req.headers.authorization !== basic(endpoint.token)) {
    res.writeHead(401).end()
    return
  }
  // The TUI probes its local cwd, then falls back to the shared service's
  // startup directory. Neither identifies the selected SSH workspace.
  const url = URL.parse(req.url, "http://localhost")
  if (!url) return res.writeHead(400).end()
  if (url.searchParams.get("location[directory]") === process.cwd()) {
    url.searchParams.set("location[directory]", endpoint.directory)
  }
  const current = endpoint
  if (current.failed) return res.writeHead(502).end()
  function disconnected() {
    if (current !== endpoint || current.failed) return
    current.failed = true
    console.log(current.socketPath)
  }
  const upstream = request({
    socketPath: current.socketPath, agent: false, method: req.method, path: url.pathname + url.search,
    headers: { ...req.headers, authorization: basic(endpoint.password),
      "x-opencode-directory": encodeURIComponent(endpoint.directory) },
  }, response => {
    if (response.statusCode === 401) disconnected()
    res.writeHead(response.statusCode, response.headers)
    response.on("error", () => res.destroy()).pipe(res)
  })
  upstream.on("error", () => {
    if (res.destroyed) return
    disconnected()
    if (res.headersSent) res.destroy()
    else res.writeHead(502).end()
  })
  res.on("close", () => upstream.destroy())
  req.pipe(upstream)
})

// Terminal WebSockets authenticate with a single-use ticket issued over HTTP.
// Pass the handshake through without attaching the service password.
server.on("upgrade", (req, client, head) => {
  const url = URL.parse(req.url, "http://localhost")
  if (!url || req.method !== "GET" || !/^\/api\/experimental\/persistent-pty\/[^/]+\/connect$/.test(url.pathname) ||
      !url.searchParams.get("ticket")) {
    return client.destroy()
  }
  const upstream = connect(endpoint.socketPath)
  upstream.on("error", () => client.destroy())
  client.on("error", () => upstream.destroy())
  upstream.write(`GET ${url.pathname}${url.search} HTTP/1.1\r\n`)
  for (const [name, value] of Object.entries(req.headers)) upstream.write(`${name}: ${value}\r\n`)
  upstream.write("\r\n")
  upstream.write(head)
  client.pipe(upstream).pipe(client)
})

for await (const line of createInterface({ input: process.stdin })) {
  endpoint = JSON.parse(line)
  if (!server.listening) server.listen(0, "127.0.0.1", () => console.log(`http://127.0.0.1:${server.address().port}`))
}
process.exit()
