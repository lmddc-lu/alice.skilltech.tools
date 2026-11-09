// Confirmation the chat endpoints ask for when a new message contains
// personal data. The API refuses the message with a 409 listing what it
// found; the user then re-sends it with a choice. IBANs, card numbers and
// matricules are masked whatever the choice.

// mask: every detection is replaced by a placeholder before the AI sees it.
// keep: only IBANs, card numbers and matricules are.
export type PiiChoice = 'mask' | 'keep';

export interface DetectedPii {
  type: string;
  surface: string;
}

// A run of message text, flagged when it is one of the detected words.
export interface TextPart {
  text: string;
  detected: boolean;
}

const PII_CONFIRMATION_REQUIRED = 'pii_confirmation_required';

// Splits `content` around every occurrence of the detected words, so the
// message bubble can highlight them. Longer words win when two overlap.
export function splitOnDetected(content: string, detected: DetectedPii[]): TextPart[] {
  const words = [...new Set(detected.map((d) => d.surface).filter((s) => s.length > 0))].sort(
    (a, b) => b.length - a.length
  );
  if (words.length === 0) return [{ text: content, detected: false }];
  return splitOnMatches(content, new RegExp(words.map(escapeRegExp).join('|'), 'g'));
}

// The pii-filter service's placeholders, e.g. [PERSON_1] or [EMAIL_ADDRESS_2].
const PLACEHOLDER_PATTERN = /\[[A-Z][A-Z_]*_\d+\]/g;

// Splits text the AI received around its placeholders, so the message bubble
// can mark the masked words.
export function splitOnPlaceholders(content: string): TextPart[] {
  return splitOnMatches(content, PLACEHOLDER_PATTERN);
}

// Splits `content` into the matches of the global `pattern` (detected) and
// the text between them.
function splitOnMatches(content: string, pattern: RegExp): TextPart[] {
  const parts: TextPart[] = [];
  let last = 0;
  for (const match of content.matchAll(pattern)) {
    if (match.index > last) parts.push({ text: content.slice(last, match.index), detected: false });
    parts.push({ text: match[0], detected: true });
    last = match.index + match[0].length;
  }
  if (last < content.length) parts.push({ text: content.slice(last), detected: false });
  return parts;
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// The detections of a refused message, or null when the refusal is something
// else. Reads a clone so the caller can still read the body for other refusals.
export async function readPiiConfirmation(response: Response): Promise<DetectedPii[] | null> {
  if (response.status !== 409) return null;
  try {
    const body = (await response.clone().json()) as {
      detail?: { code?: string; detected?: DetectedPii[] };
    };
    if (body.detail?.code !== PII_CONFIRMATION_REQUIRED) return null;
    return body.detail.detected ?? [];
  } catch {
    return null;
  }
}
