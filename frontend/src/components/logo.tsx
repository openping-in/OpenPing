import { Link } from "@tanstack/react-router"

// Own module so the public pages don't pull in the dashboard shell just for the mark.
export function Logo({ size = 34 }: { size?: number }) {
  return (
    <svg role="img" aria-label="OpenPing" width={size} height={size} viewBox="0 0 100 100" className="block flex-none">
      <path d="M82 38.8A35 35 0 1 1 62.5 20.3" fill="none" stroke="#FF7638" strokeWidth="17" />
      <path d="M28 91.1 11.9 75 9.5 93.5z" fill="#FF7638" />
      <circle cx="84" cy="13" r="7.5" fill="#FF7638" />
    </svg>
  )
}

// The name beside the mark, and what both link to on the sign-in pages.
export function BrandName({ className }: { className?: string }) {
  return <span className={className}>OpenPing</span>
}

export function BrandLink({ className, children }: { className?: string; children: React.ReactNode }) {
  return <Link to="/" className={className}>{children}</Link>
}
