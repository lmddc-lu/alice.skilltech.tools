// Colours derived from a chatbot's branding (accent and header colours), set
// as CSS custom properties on the pages that wear it.

// Text colours a coloured surface can carry; the dark one matches the default
// --on-primary in styles.scss.
const DARK_TEXT = '#232323';
const LIGHT_TEXT = '#ffffff';
const HEX_COLOR = /^#[0-9a-f]{6}$/i;

export class InvalidBrandingColorError extends Error {
  constructor(color: string) {
    super(`Branding colour must be #rrggbb, got ${JSON.stringify(color)}`);
    this.name = 'InvalidBrandingColorError';
  }
}

// WCAG relative luminance of an #rrggbb colour.
function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

// The text colour that reads best on `background`: dark or white.
export function readableTextOn(background: string): string {
  if (!HEX_COLOR.test(background)) throw new InvalidBrandingColorError(background);
  return contrast(background, DARK_TEXT) >= contrast(background, LIGHT_TEXT) ? DARK_TEXT : LIGHT_TEXT;
}

// The built-in header logo for a header colour: the black-lettered version
// when the header is light enough to need dark text, the white one otherwise.
// A null colour is the default dark header.
export function defaultHeaderLogoUrl(header: string | null): string {
  return header !== null && readableTextOn(header) === DARK_TEXT
    ? '/icons/alice_logo2.svg'
    : '/icons/alice_logo.svg';
}

// Custom properties for an element showing a chatbot's branding. The accent
// becomes the primary colour, with a lighter hover shade and a readable text
// colour on it; the header colour becomes the chat header background, with a
// readable text colour on it. A null colour keeps the defaults from
// styles.scss.
export function brandingColorStyle(
  accent: string | null,
  header: string | null
): Record<string, string> {
  const accentStyle: Record<string, string> =
    accent === null
      ? {}
      : {
          '--primary-color': accent,
          '--primary-hover': `color-mix(in srgb, ${accent} 85%, white)`,
          '--on-primary': readableTextOn(accent),
        };
  const headerStyle: Record<string, string> =
    header === null ? {} : { '--header-bg': header, '--on-header': readableTextOn(header) };
  return { ...accentStyle, ...headerStyle };
}
