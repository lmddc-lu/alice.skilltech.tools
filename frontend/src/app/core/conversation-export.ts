// Export of a chat conversation as a Markdown file or as a printable page
// (the browser's print dialog saves it as PDF). Shared by the public chat,
// the room chat and the teacher's room transcript.

import { ChatMessage, ChatMessageRole } from '../interfaces/chat-i';
import { citationIds, groupCitations, renumberCitationMarkers } from './citations';
import { parseMlang } from './mlang';

export interface ConversationExportLabels {
  roles: Record<ChatMessageRole, string>;
  sources: string;
  exportedAt: string;
}

function messageToMarkdown(
  message: ChatMessage,
  labels: ConversationExportLabels,
  lang: string
): string {
  const citations = message.citations ?? [];
  const lines = [
    `### ${labels.roles[message.role]}`,
    '',
    renumberCitationMarkers(message.content, citationIds(citations)),
  ];
  const sources = groupCitations(citations, message.content);
  if (sources.length > 0) {
    lines.push('', `${labels.sources}:`);
    for (const source of sources) {
      const ids = source.ids.map((id) => `[${id}]`).join('');
      const link = source.source_url ? ` (<${source.source_url}>)` : '';
      lines.push(`- ${ids} ${parseMlang(source.file_name, lang)}${link}`);
    }
  }
  return lines.join('\n');
}

export function conversationToMarkdown(
  title: string,
  messages: ChatMessage[],
  labels: ConversationExportLabels,
  exportedAt: string,
  lang: string
): string {
  const header = `# ${title}\n\n_${labels.exportedAt}: ${exportedAt}_`;
  const body = messages.map((message) => messageToMarkdown(message, labels, lang));
  return [header, ...body].join('\n\n---\n\n') + '\n';
}

// "Histoire - 2026-10-12.md": the title without characters file systems refuse.
export function exportFileName(title: string, date: Date, extension: string): string {
  const safeTitle =
    title
      .replace(/[\\/:*?"<>|]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim() || 'conversation';
  const day = date.toISOString().slice(0, 10);
  return `${safeTitle} - ${day}.${extension}`;
}

export function downloadTextFile(fileName: string, content: string, mimeType: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: mimeType }));
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

// Lifts the chat's scroll containers and fixed heights so every message is
// printed, and hides controls that mean nothing on paper.
const PRINT_CSS = `
  /* the copied messages restart their fade-in, and print() runs before it
     ends: without this they are printed at their transparent first frame */
  *, *::before, *::after {
    animation: none !important;
    transition: none !important;
  }
  /* browsers drop backgrounds when printing by default, which erases the
     dark user bubble and turns its white text dark */
  html {
    print-color-adjust: exact;
    -webkit-print-color-adjust: exact;
  }
  html, body {
    height: auto !important;
    overflow: visible !important;
    background: #fff !important;
  }
  [data-print-frame] {
    display: block !important;
    position: static !important;
    height: auto !important;
    max-height: none !important;
    overflow: visible !important;
  }
  .conversation-print-title,
  .conversation-print-date {
    max-width: 1000px;
    margin-left: auto;
    margin-right: auto;
    padding: 0 1.5rem;
  }
  .conversation-print-title {
    margin-top: 0;
    margin-bottom: 4px;
    font-size: 1.25rem;
  }
  .conversation-print-date {
    margin-top: 0;
    margin-bottom: 16px;
    color: #555;
    font-size: 0.85rem;
  }
  /* a scroll box prints its scrollbar and clips what overflows */
  .message-text {
    overflow: visible !important;
  }
  button, .debug-chunks, .citation-tooltip {
    display: none !important;
  }
  /* a long answer flows across pages, only its small blocks stay whole:
     keeping a whole message together pushes it to the next page and
     leaves a blank one behind */
  .message-text h1, .message-text h2, .message-text h3, .message-text h4 {
    break-after: avoid;
  }
  .message-text li, .message-text pre, .message-text tr, .message-text img,
  .citation-item {
    break-inside: avoid;
  }
`;

function stylesLoaded(doc: Document): Promise<void> {
  const links = Array.from(doc.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]'));
  return Promise.all(
    links.map(
      (link) =>
        new Promise<void>((resolve) => {
          if (link.sheet) {
            resolve();
            return;
          }
          // a stylesheet that fails to load only loses its styling
          link.addEventListener('load', () => resolve(), { once: true });
          link.addEventListener('error', () => resolve(), { once: true });
        })
    )
  ).then(() => doc.fonts.ready.then(() => undefined));
}

// The copied images (avatars, pictures in answers) load again in the frame;
// printing before they are decoded leaves them blank or half drawn.
function imagesLoaded(doc: Document): Promise<void> {
  const images = Array.from(doc.images);
  return Promise.all(
    // an image that fails to load only loses its picture
    images.map((image) => image.decode().catch(() => undefined))
  ).then(() => undefined);
}

// The source wrapped in attribute-only copies of its ancestors, so the app's
// descendant selectors (e.g. ".chat-interface .chat-messages") still match.
function cloneWithAncestors(source: HTMLElement): HTMLElement {
  let wrapped = source.cloneNode(true) as HTMLElement;
  wrapped.setAttribute('data-print-frame', '');
  let ancestor = source.parentElement;
  while (ancestor && ancestor !== document.body) {
    const shell = ancestor.cloneNode(false) as HTMLElement;
    shell.setAttribute('data-print-frame', '');
    shell.appendChild(wrapped);
    wrapped = shell;
    ancestor = ancestor.parentElement;
  }
  return wrapped;
}

// Prints the rendered conversation (math and diagrams included) from a hidden
// frame holding a copy of the app's styles, so the page around the chat is
// left out. The user saves it as PDF from the print dialog.
export async function printConversation(
  source: HTMLElement,
  title: string,
  dateLine: string
): Promise<void> {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;';
  document.body.appendChild(frame);

  const frameWindow = frame.contentWindow;
  const doc = frame.contentDocument;
  if (!frameWindow || !doc) {
    frame.remove();
    throw new Error('Print frame has no document');
  }

  doc.documentElement.lang = document.documentElement.lang;
  doc.title = title;
  const base = doc.createElement('base');
  base.href = document.baseURI;
  doc.head.appendChild(base);
  for (const node of Array.from(document.querySelectorAll('link[rel="stylesheet"], style'))) {
    doc.head.appendChild(node.cloneNode(true));
  }
  const printStyle = doc.createElement('style');
  printStyle.textContent = PRINT_CSS;
  doc.head.appendChild(printStyle);

  const heading = doc.createElement('h1');
  heading.className = 'conversation-print-title';
  heading.textContent = title;
  const date = doc.createElement('p');
  date.className = 'conversation-print-date';
  date.textContent = dateLine;
  doc.body.append(heading, date, cloneWithAncestors(source));

  await Promise.all([stylesLoaded(doc), imagesLoaded(doc)]);
  frameWindow.addEventListener('afterprint', () => frame.remove(), { once: true });
  frameWindow.focus();
  frameWindow.print();
}
