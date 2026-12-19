// Guides on the public website. Every help link in the app is built here.
export const docsUrl = (guide = "") => `https://www.openping.in/docs${guide && `/${guide}`}`

// The first match wins, so deeper pages come before their section.
const GUIDES: [RegExp, string][] = [
  [/^\/dashboard\/inbox/, "inbox"],
  [/^\/dashboard\/contacts/, "contacts"],
  [/^\/dashboard\/automation/, "automation"],
  [/^\/dashboard\/broadcasts(\/new)?\/?$/, "send-a-campaign"],
  [/^\/dashboard\/broadcasts\//, "campaign-report"],
  [/^\/dashboard\/templates\/./, "create-a-template"],
  [/^\/dashboard\/templates/, "templates"],
  [/^\/dashboard\/settings/, "settings"],
  [/^\/dashboard\/?$/, "overview"],
]

/** The guide for an app page; the docs home when a page has none. */
export const guideFor = (path: string) => GUIDES.find(([page]) => page.test(path))?.[1] ?? ""
