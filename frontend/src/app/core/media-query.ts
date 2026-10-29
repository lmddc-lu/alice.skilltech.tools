import { DestroyRef, Signal, inject, signal } from '@angular/core';

// A signal holding whether the viewport matches a CSS media query such as
// '(max-width: 768px)', updated when the match changes. Must be called in an
// injection context.
export function mediaQuerySignal(query: string): Signal<boolean> {
  const mediaQuery = window.matchMedia(query);
  const matches = signal(mediaQuery.matches);
  const onChange = (e: MediaQueryListEvent) => matches.set(e.matches);
  mediaQuery.addEventListener('change', onChange);
  inject(DestroyRef).onDestroy(() =>
    mediaQuery.removeEventListener('change', onChange)
  );
  return matches.asReadonly();
}
