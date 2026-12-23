import { createRouter } from "@tanstack/react-router"

import { hydrate } from "./ext/app"
import { routeTree } from "./routeTree.gen"

// A deploy removes the old bundles; reload a stale tab onto the new build (at most once per 10s to avoid a loop).
if (typeof window !== "undefined") {
  window.addEventListener("vite:preloadError", () => {
    if (Date.now() - Number(sessionStorage.getItem("chunk-reload") ?? 0) < 10_000) return
    sessionStorage.setItem("chunk-reload", String(Date.now()))
    location.reload()
  })
}

export function getRouter() {
  return createRouter({
    routeTree,
    scrollRestoration: true,
    defaultPreload: "intent",
    hydrate,
  })
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof getRouter>
  }
}
