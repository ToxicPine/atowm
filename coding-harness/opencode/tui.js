// OpenCode supplies its own Solid runtime to TUI plugins.
import { createEffect, createRoot, onCleanup } from "solid-js"
import { observe } from "../server.js"

export default {
  id: "atowm",
  setup(ctx) {
    const path = process.env.ATOWM_AGENT_HOOK
    if (!path) return
    // The CLI has captured this window's session environment. Keep its
    // control grant out of any service the TUI subsequently restarts.
    for (const key of Object.keys(process.env)) {
      if (key !== "ATOWM_AGENT_HOOK" && key.startsWith("ATOWM_")) delete process.env[key]
    }
    return createRoot(dispose => {
      const observer = observe(ctx, path)
      createEffect(() => {
        const ids = ctx.ui.tabs.list().map(tab => tab.sessionID)
        const current = ctx.ui.router.current().sessionID
        if (current) ids.push(current)
        observer.open(ids)
      })
      onCleanup(observer.close)
      return dispose
    })
  },
}
