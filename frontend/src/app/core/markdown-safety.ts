// Markdown rendering safety for untrusted text: chat answers, student
// messages shown to the teacher, cited document chunks and room summaries.
// Two layers run in order: a marked extension that prints raw HTML as text,
// then a DOMPurify pass over the final HTML.

import DOMPurify from 'dompurify';
import { MarkedExtension, Tokens } from 'marked';

// Raw HTML tags still rendered as HTML: the citation badge that
// formatCitations() injects, and the attribute-free sub/sup/br tags that
// model answers use for formulas (H<sub>2</sub>O) and table line breaks.
const ALLOWED_RAW_HTML_RE =
  /^(?:<sup class="inline-citation" data-citation-id="\d+" tabindex="0">|<\/?(?:sub|sup)>|<br\s*\/?>)$/;

const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (char) => HTML_ESCAPES[char]);
}

// Prints raw HTML found in the markdown source as text, so a message cannot
// add elements, inline styles or app CSS classes (e.g. a full-screen
// overlay) to the page. KaTeX and mermaid output do not go through this
// renderer and are unaffected.
export const escapeRawHtml: MarkedExtension = {
  renderer: {
    html(token: Tokens.HTML | Tokens.Tag): string {
      return ALLOWED_RAW_HTML_RE.test(token.text) ? token.text : escapeHtml(token.text);
    },
  },
};

// Own instance, so hooks added here never touch the DOMPurify instance
// mermaid uses, and mermaid's hook changes never touch this one.
const purify = DOMPurify(window);

// Images load without a click, so an external src can carry conversation
// text to another server in its URL. Only same-origin images keep their src;
// a src that is not a valid URL is dropped too.
purify.addHook('uponSanitizeAttribute', (node, data) => {
  if (node.nodeName !== 'IMG' || data.attrName !== 'src') return;
  const origin = window.location.origin;
  const sameOrigin =
    URL.canParse(data.attrValue, origin) && new URL(data.attrValue, origin).origin === origin;
  if (!sameOrigin) data.keepAttr = false;
});

// Angular's built-in sanitizer strips inline `style` attributes, but KaTeX
// positions every glyph through inline styles (height/top/vertical-align),
// so DOMPurify is used instead. Form controls and style elements are
// forbidden on top of DOMPurify's defaults.
export function sanitizeMarkdownHtml(html: string): string {
  return purify.sanitize(html, {
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select'],
  });
}
