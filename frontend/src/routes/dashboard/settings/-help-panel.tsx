import { docsUrl } from "@/lib/docs"

import { Panel, PanelHead, SettingRow } from "./-parts"

const BOOK = "M5 4.5h5a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H5zM19 4.5h-5a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h5z"
const MEGAPHONE = "M4 10.5v3A1.5 1.5 0 0 0 5.5 15H8l7 4V5L8 9H5.5A1.5 1.5 0 0 0 4 10.5zM18.5 9.5a3.5 3.5 0 0 1 0 5"
const ALERT = "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 8v4.5M12 16h.01"
const REPORT = "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4zM12 7.5v3M12 13.5h.01"

export function HelpPanel() {
  return (
    <Panel label="Help">
      <PanelHead title="Help" sub="Step-by-step guides with pictures." />
      <SettingRow icon={BOOK} title="Documentation" value="Every page of the app" href={docsUrl()} />
      <SettingRow icon={MEGAPHONE} title="Your first campaign" value="Zero to sent in seven steps" href={docsUrl("first-campaign")} />
      <SettingRow icon={ALERT} title="Fix a problem" value="Find it, and see what to do" href={docsUrl("fix-a-problem")} />
      <SettingRow icon={REPORT} title="Report a problem" value="Tell us on GitHub" href="https://github.com/openping-in/OpenPing/issues" />
    </Panel>
  )
}
