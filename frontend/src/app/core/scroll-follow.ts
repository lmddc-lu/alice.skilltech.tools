// Chat views follow a streaming answer only while the reader is at the
// bottom: someone who scrolled up to reread is not pulled back down.

// Distance from the bottom, in pixels, still counted as "at the bottom".
export const FOLLOW_THRESHOLD_PX = 80;

// Whether the scroll container shows its end, within `thresholdPx`.
export function isNearBottom(container: HTMLElement, thresholdPx: number): boolean {
  return container.scrollHeight - container.scrollTop - container.clientHeight <= thresholdPx;
}
