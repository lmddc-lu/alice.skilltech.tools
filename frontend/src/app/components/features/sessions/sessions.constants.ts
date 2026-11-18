// Product constants of supervised sessions, shared by the teacher and student
// views so the wording and the states agree.

// A room with no activity for this long shows as idle on the dashboard.
export const IDLE_AFTER_MS = 3 * 60_000;
// Students see the "closing soon" banner this long before the end time.
export const CLOSING_SOON_MS = 5 * 60_000;
// The server heartbeats every 15 s; three missed ones mean a dead connection.
export const SSE_WATCHDOG_MS = 45_000;
// A stream the browser gave up on (an HTTP error, e.g. during a deploy) is
// retried this often.
export const SSE_RETRY_MS = 5_000;
// Refresh cadence of the "x ago" labels and countdowns.
export const CLOCK_TICK_MS = 5_000;
// The sessions list is a plain fetch; refresh it while something is live.
export const LIST_POLL_MS = 30_000;
// Past sessions per page of the list.
export const PAST_PAGE_SIZE = 10;
// The search and chatbot filter show from this many past sessions on.
export const PAST_FILTERS_FROM = 5;
// Sessions must end within this many hours of creation (API setting mirror).
export const MAX_SESSION_HOURS = 24;
export const MAX_ROOMS = 60;
