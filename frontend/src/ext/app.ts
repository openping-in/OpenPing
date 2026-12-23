// See README.md. Loaded with every page: keep it small.

// More of GET /auth/me than this app knows.
export type UserExtra = Record<never, never>

// Awaited before the first page renders in the browser.
export async function hydrate(): Promise<void> {}
