// Guides on the public website. Every help link in the app is built here.
export const docsUrl = (guide = "") => `https://www.openping.in/docs${guide && `/${guide}`}`

type Guide = { guide: string; title: string }

// The first match wins, so deeper pages come before their section.
const GUIDES: [RegExp, string, string][] = [
  [/^\/dashboard\/inbox/, "inbox", "The shared inbox"],
  [/^\/dashboard\/contacts/, "contacts", "Contacts"],
  [/^\/dashboard\/automation/, "automation", "Build your first automation"],
  [/^\/dashboard\/broadcasts(\/new)?\/?$/, "send-a-campaign", "Send a campaign"],
  [/^\/dashboard\/broadcasts\//, "campaign-report", "Read the campaign report"],
  [/^\/dashboard\/templates\/./, "create-a-template", "Create a template"],
  [/^\/dashboard\/templates/, "templates", "Message templates"],
  [/^\/dashboard\/settings/, "settings", "Settings"],
  [/^\/dashboard\/?$/, "overview", "The Overview page"],
]

/** The guide for an app page, if it has one. */
export function guideFor(path: string): Guide | null {
  const hit = GUIDES.find(([page]) => page.test(path))
  return hit ? { guide: hit[1], title: hit[2] } : null
}
