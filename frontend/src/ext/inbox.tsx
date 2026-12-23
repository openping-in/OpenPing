// See README.md. The inbox's view of a contact.
import { Link } from "@tanstack/react-router"
import type { ComponentType, ReactNode } from "react"

import { Soon } from "@/components/op"

export function ContactButton({ phone, className, children }: {
  contactId: string; name: string; phone: string | null; className: string; children: ReactNode
}) {
  if (!phone) return null
  return <Link to="/dashboard/contacts" search={{ q: phone }} aria-label="View contact" className={className}>{children}</Link>
}

// Under the contact's details in the side panel.
export const ContactPanel: ComponentType<{ contactId: string | null; name: string }> = () => (
  <div className="op-soon flex flex-col items-center gap-2 rounded-2xl p-4 text-center text-[13px] text-[var(--op-muted)]"><Soon />Lifetime value, orders, tags and notes</div>
)
