export const CHANNEL_NAME: Record<string, string> = { whatsapp: "WhatsApp", instagram: "Instagram" };

export function ChannelIcon({ channel, size = 14 }: { channel: string; size?: number }) {
  const name = CHANNEL_NAME[channel] ?? channel;
  return (
    <svg role="img" aria-label={name} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={channel === "instagram" ? "#D62976" : "#22A04B"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="flex-none">
      <title>{name}</title>
      {channel === "instagram"
        ? <><rect x="3.5" y="3.5" width="17" height="17" rx="5" /><circle cx="12" cy="12" r="4" /><path d="M17 7h.01" /></>
        : <path d="M12 3.5a8.5 8.5 0 0 1 7.4 12.7l1.1 4.3-4.4-1.1A8.5 8.5 0 1 1 12 3.5z" />}
    </svg>
  );
}
