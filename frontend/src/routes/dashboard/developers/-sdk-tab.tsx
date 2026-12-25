import { useState } from "react"

import { Button } from "@/components/ui/button"
import { API } from "@/lib/api"

import { Section, Segmented } from "../templates/-form-parts"
import { Code, Columns } from "./-parts"
import { SDKS } from "./-sdks"

export function SdkTab({ onTokens }: { onTokens: () => void }) {
  const [name, setName] = useState(SDKS[0].name)
  const sdk = SDKS.find((s) => s.name === name)!
  return (
    <Columns
      code={
        <Section n={3} title="Run your first call" sub="It prints how many contacts you have.">
          <Code label="First call" text={sdk.code} />
          <Button asChild variant="outline" className="justify-self-start">
            <a href={`https://openping.in/docs/${sdk.guide}`} target="_blank" rel="noreferrer">Open the {sdk.name} guide</a>
          </Button>
        </Section>
      }
    >
      <Section n={1} title="Install it" sub="Choose your language, then run this in your project.">
        <div className="justify-self-start">
          <Segmented label="Language" options={SDKS.map((s) => ({ id: s.name, label: s.name }))} value={name} onChange={setName} />
        </div>
        <Code label="Install" text={sdk.install} />
      </Section>
      <Section n={2} title="Save your address and token" sub="Put these in your project’s .env file. The token needs the “View contacts” access.">
        <Code label="Settings" text={`OPENPING_URL=${new URL(API, window.location.origin).href}\nOPENPING_TOKEN=op_pat_your_token`} />
        <Button type="button" variant="outline" className="justify-self-start" onClick={onTokens}>Get a token</Button>
      </Section>
    </Columns>
  )
}
