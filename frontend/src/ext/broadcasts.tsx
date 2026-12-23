// See README.md. A campaign's page. `detail` is GET /broadcasts/{id} as it came.
import type { ComponentType, ReactNode } from "react"

export type Detail = { broadcast: { id: string; status: string }; counts?: Record<string, number> } & Record<string, unknown>

// In the line under the title, and beside the buttons.
export const BroadcastNote: ComponentType<{ detail: Detail }> = () => null
export const BroadcastActions: ComponentType<{ detail: Detail; className: string }> = () => null
// More [label, value] rows in its details.
export const broadcastRows: (detail: Detail) => [string, ReactNode][] = () => []
