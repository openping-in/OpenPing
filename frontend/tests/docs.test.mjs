import assert from "node:assert/strict"
import test from "node:test"

import { docsUrl, guideFor } from "../src/lib/docs.ts"

test("each page opens its own guide", () => {
  const expected = {
    "/dashboard": "overview",
    "/dashboard/": "overview",
    "/dashboard/inbox": "inbox",
    "/dashboard/contacts": "contacts",
    "/dashboard/automation/7": "automation",
    "/dashboard/broadcasts": "send-a-campaign",
    "/dashboard/broadcasts/new": "send-a-campaign",
    "/dashboard/broadcasts/7": "campaign-report",
    "/dashboard/templates": "templates",
    "/dashboard/templates/new": "create-a-template",
    "/dashboard/templates/7/edit": "create-a-template",
    "/dashboard/settings": "settings",
  }
  for (const [path, guide] of Object.entries(expected)) assert.equal(guideFor(path)?.guide, guide, path)
})

test("a page without a guide has none, and no guide means the docs home", () => {
  assert.equal(guideFor("/dashboard/unknown"), null)
  assert.equal(docsUrl(), "https://www.openping.in/docs")
  assert.equal(docsUrl("inbox"), "https://www.openping.in/docs/inbox")
})
