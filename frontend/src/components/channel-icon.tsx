import { useId } from "react"

export const CHANNEL_NAME: Record<string, string> = {
  whatsapp: "WhatsApp",
  instagram: "Instagram",
  neutral: "All channels",
}

export function ChannelIcon({ channel, size = 14 }: { channel: string; size?: number }) {
  const gradId = useId()
  const name = CHANNEL_NAME[channel] ?? channel

  if (channel === "whatsapp") {
    return (
      <svg role="img" aria-label={name} width={size} height={size} viewBox="0 0 24 24" fill="none" className="flex-none">
        <title>{name}</title>
        <path
          fill="#25D366"
          d="M12.03 2C6.51 2 2.03 6.48 2.03 12c0 1.76.46 3.48 1.34 5L2 22l5.13-1.34A9.97 9.97 0 0 0 12.03 22c5.52 0 10-4.49 10-10a9.97 9.97 0 0 0-2.92-7.08A9.93 9.93 0 0 0 12.03 2Z"
        />
        <path
          fill="#FFFFFF"
          d="M17.56 15.66c-.23.65-1.35 1.24-1.87 1.32-.48.07-1.08.1-1.74-.11-.4-.13-.92-.3-1.58-.58-2.77-1.2-4.58-3.99-4.72-4.18-.14-.18-1.13-1.5-1.13-2.86 0-1.36.71-2.03.97-2.31.25-.28.55-.35.74-.35.18 0 .37 0 .53.01.17.01.4-.06.62.48.23.55.79 1.92.86 2.06.07.14.11.3.02.48-.09.19-.14.3-.28.46-.14.16-.29.36-.42.49-.14.14-.28.29-.12.56.16.28.72 1.19 1.54 1.92 1.06.95 1.95 1.24 2.23 1.38.28.14.44.12.6-.07.16-.18.69-.81.88-1.09.18-.28.37-.23.62-.14.25.09 1.62.76 1.89.9.28.14.46.21.53.32.07.12.07.67-.16 1.32Z"
        />
      </svg>
    )
  }

  if (channel === "instagram") {
    return (
      <svg role="img" aria-label={name} width={size} height={size} viewBox="0 0 24 24" fill="none" className="flex-none">
        <title>{name}</title>
        <defs>
          <radialGradient id={gradId} cx="30%" cy="107%" r="150%">
            <stop offset="0%" stopColor="#FDF497" />
            <stop offset="10%" stopColor="#FDF497" />
            <stop offset="45%" stopColor="#FD5949" />
            <stop offset="65%" stopColor="#D6249F" />
            <stop offset="100%" stopColor="#285AEB" />
          </radialGradient>
        </defs>
        <rect x="2" y="2" width="20" height="20" rx="5.5" fill={`url(#${gradId})`} />
        <rect x="5.5" y="5.5" width="13" height="13" rx="3.8" stroke="#FFFFFF" strokeWidth="1.7" />
        <circle cx="12" cy="12" r="3.1" stroke="#FFFFFF" strokeWidth="1.7" />
        <circle cx="15.8" cy="8.2" r="1" fill="#FFFFFF" />
      </svg>
    )
  }

  return (
    <svg role="img" aria-label={name} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" className="flex-none text-[var(--op-muted)]">
      <title>{name}</title>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.8 12h16.4M12 3.5a12.5 12.5 0 0 1 0 17M12 3.5a12.5 12.5 0 0 0 0 17" />
    </svg>
  )
}
