// See README.md. Contact imports.
import type { ComponentType } from "react"

// Under the column mapping. `params` are added to the upload's request; a `problem` holds it back.
export const ImportOptions: ComponentType<{
  file: File
  // Columns already mapped.
  used: string[]
  onChange: (params: Record<string, string>, problem: string) => void
}> = () => null

export const ImportReport: ComponentType<{ uploadId: string }> = () => null
