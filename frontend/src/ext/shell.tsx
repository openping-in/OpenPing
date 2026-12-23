// See README.md. The dashboard's frame: menu, top bar, search, and what a person may open.
import type { useNavigate } from "@tanstack/react-router"
import type { ComponentType, ReactNode } from "react"

import type { MeUser } from "@/lib/auth"

export { RailFooter } from "@/components/rail-footer"

export type NavItem = { id: string; label: string; to: string; icon: string }
export type Shortcut = { label: string; sub: string; words: string; to: string; hash?: string }
export type Hit = { id: string; group: string; label: string; sub?: string; go: () => void }

// Right after Overview, and before Settings.
export const MENU: NavItem[] = []
export const GENERAL: NavItem[] = []
export const CONTACTS_LABEL: string = "Contacts"
export const SHORTCUTS: Shortcut[] = []

// Whether this person may do something: "inbox.view", "broadcasts.create", "contacts.import"…
const everything = () => true
export const useCan = (): ((action: string) => boolean) => everything

// Which pages the menu lists.
export const useNavFilter = (): ((to: string) => boolean) => everything

// The top bar's search: which pages it may reach, and more records to look in. The same object until
// what it depends on changes; `load` runs once per focus.
export type SearchExtras<Lists = unknown> = {
  shows: (to: string, hash?: string) => boolean
  load: () => Promise<Lists>
  hits: (lists: Lists, has: (text: string) => boolean, navigate: ReturnType<typeof useNavigate>) => Hit[]
}
const nothingMore: SearchExtras = { shows: everything, load: async () => null, hits: () => [] }
export const useSearchExtras = (): SearchExtras => nothingMore

// Around the whole dashboard, above its top bar, and in the top bar.
export function ShellGate({ children }: { user: MeUser; page: ReactNode; children: ReactNode }) {
  return <>{children}</>
}
export const ShellTop: ComponentType<{ user: MeUser }> = () => null
export function TopBarExtra(): ReactNode {
  return null
}
// Shown beside the person's name.
export const useRoleLabel = (): string => ""

// Someone who can work without a WhatsApp number of their own skips onboarding. null: not known yet.
export const useOnboardingExempt = (): boolean | null => false

// Someone else connects the numbers, so this person can only look; the note says who.
export const useNumbersManaged = (): boolean => false
export const NumbersNote: ComponentType<{ short?: boolean }> = () => null

// On the overview, for someone who can't open much of it.
export const OverviewNote: ComponentType<{ inbox: boolean; campaigns: boolean }> = () => null
