import { DestroyRef, Signal, inject, signal } from '@angular/core';

// A signal holding the current time (ms since epoch), refreshed every
// `intervalMs`. Drives "x s ago" labels, idle states and countdowns without a
// per-row timer. Must be called in an injection context.
export function nowSignal(intervalMs: number): Signal<number> {
  const now = signal(Date.now());
  const handle = setInterval(() => now.set(Date.now()), intervalMs);
  inject(DestroyRef).onDestroy(() => clearInterval(handle));
  return now.asReadonly();
}
