// Citation markers in model output. Pure helpers used by the message list to
// render badges and group the source links under a message.

import { Citation, GroupedCitation } from '../interfaces/chat-i';

// A marker names one source id, a list or a range, in [] or 【】: [3], [3, 5],
// [2-4], 【3】. A [n](...) markdown link is not a marker. Same grammar as the
// API (api/app/services/citation_service.py).
const ITEM = String.raw`\d+(?:\s*[-–]\s*\d+)?`;
const LIST = String.raw`${ITEM}(?:\s*[,;]\s*${ITEM})*`;
const MARKER_SOURCE = String.raw`\[\s*(${LIST})\s*\](?!\()|【\s*(${LIST})\s*】`;
const ITEM_SOURCE = String.raw`(\d+)(?:\s*[-–]\s*(\d+))?`;

// CJK citation brackets never occur in valid LaTeX, so they can be dropped
// from inside a formula; [n] optional args (e.g. \sqrt[3]) are left intact.
const MATH_CITATION_SOURCE = String.raw`【\s*${LIST}\s*】`;
// A citation flush against a closing $$/$ places its <sup> badge directly
// after the delimiter, which breaks marked-katex's closing rule (it requires
// whitespace, punctuation, or end-of-string after the delimiter). A leading
// space on the following segment keeps the formula recognizable as math.
const LEADING_MARKER_RE = new RegExp(`^(?:${MARKER_SOURCE})`);

// Spans that never hold citations: code blocks (an unclosed fence, as while
// streaming, runs to the end), inline code, and KaTeX math ($$...$$, $...$).
// Brackets in code are code (a Python list, arr[1]), and citation markup
// injected into math corrupts the LaTeX passed to KaTeX.
const NON_PROSE_SPAN_RE =
  /(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]+`|\$\$[\s\S]*?\$\$|\$(?:\\.|[^$\\\n])*?\$)/;

interface Segment {
  kind: 'prose' | 'code' | 'math';
  text: string;
}

function segmentContent(content: string): Segment[] {
  return content.split(NON_PROSE_SPAN_RE).map((text, i) => {
    if (i % 2 === 0) return { kind: 'prose', text };
    return { kind: text.startsWith('$') ? 'math' : 'code', text };
  });
}

function proseTexts(content: string): string[] {
  return segmentContent(content)
    .filter((segment) => segment.kind === 'prose')
    .map((segment) => segment.text);
}

// Body of each marker in prose, in reading order: "3", "3, 5", "2-4".
function markerBodies(content: string): string[] {
  return proseTexts(content).flatMap((text) =>
    Array.from(text.matchAll(new RegExp(MARKER_SOURCE, 'g')), (m) => m[1] ?? m[2])
  );
}

// Known ids a marker body names, in written order without repeats. A range
// names the known ids between its bounds.
function markerIds(body: string, knownIds: ReadonlySet<number>): number[] {
  const sortedKnown = [...knownIds].sort((a, b) => a - b);
  const ids: number[] = [];
  for (const item of body.matchAll(new RegExp(ITEM_SOURCE, 'g'))) {
    const first = parseInt(item[1], 10);
    const last = item[2] ? parseInt(item[2], 10) : first;
    for (const id of sortedKnown) {
      if (id >= first && id <= last && !ids.includes(id)) ids.push(id);
    }
  }
  return ids;
}

// Every number written in a marker, range bounds included. Stands in for the
// known ids while a message streams, before its citations arrive.
export function writtenCitationIds(content: string): Set<number> {
  return new Set(
    markerBodies(content).flatMap((body) =>
      Array.from(body.matchAll(/\d+/g), (m) => parseInt(m[0], 10))
    )
  );
}

export function citationIds(citations: Citation[]): Set<number> {
  return new Set(citations.map((citation) => citation.id));
}

// Renumber known citations to sequential display ids based on first
// appearance, so [1] and [5] render as [1] and [2] without visible gaps.
export function buildCitationRemap(
  content: string,
  knownIds: ReadonlySet<number>
): Map<number, number> {
  const remap = new Map<number, number>();
  for (const body of markerBodies(content)) {
    for (const id of markerIds(body, knownIds)) {
      if (!remap.has(id)) remap.set(id, remap.size + 1);
    }
  }
  return remap;
}

// Replace each marker in prose that names a known id with render(ids). Its
// unknown ids are dropped; a marker naming no known id stays as written.
function replaceMarkers(
  text: string,
  knownIds: ReadonlySet<number>,
  render: (ids: number[]) => string
): string {
  return text.replace(new RegExp(MARKER_SOURCE, 'g'), (marker, body1, body2) => {
    const ids = markerIds(body1 ?? body2, knownIds);
    return ids.length === 0 ? marker : render(ids);
  });
}

// Rewrite citation markers to the sequential ids the chat shows, one [n] per
// id, for plain text exports that keep the markers instead of rendering badges.
export function renumberCitationMarkers(content: string, knownIds: ReadonlySet<number>): string {
  const remap = buildCitationRemap(content, knownIds);
  return segmentContent(content)
    .map((segment) => {
      if (segment.kind !== 'prose') return segment.text;
      return replaceMarkers(segment.text, knownIds, (ids) =>
        ids.map((id) => `[${remap.get(id) ?? id}]`).join('')
      );
    })
    .join('');
}

// Render markers naming known ids as badges, one per id.
export function formatCitations(content: string, knownIds: ReadonlySet<number>): string {
  const remap = buildCitationRemap(content, knownIds);
  const badge = (id: number): string =>
    `<sup class="inline-citation" data-citation-id="${id}" tabindex="0">${remap.get(id) ?? id}</sup>`;
  return segmentContent(content)
    .map((segment, i, segments) => {
      if (segment.kind === 'code') return segment.text;
      if (segment.kind === 'math') {
        return segment.text.replace(new RegExp(MATH_CITATION_SOURCE, 'g'), '');
      }
      // Prose right after a formula that starts with a citation gets a space,
      // so the closing delimiter is followed by whitespace and still renders.
      const needsSpace = segments[i - 1]?.kind === 'math' && LEADING_MARKER_RE.test(segment.text);
      return (
        (needsSpace ? ' ' : '') +
        replaceMarkers(segment.text, knownIds, (ids) => ids.map(badge).join(''))
      );
    })
    .join('');
}

// Whether the cited source is a library web page. Their chunks carry a
// "url-" file id (page_file_id in sync/worker/src/core/url_adapter.py).
export function isWebPageCitation(source: Pick<Citation, 'file_id'>): boolean {
  return source.file_id?.startsWith('url-') === true;
}

export function groupCitations(
  citations: Citation[],
  content: string
): GroupedCitation[] {
  const remap = buildCitationRemap(content, citationIds(citations));
  const sorted = [...citations].sort(
    (a, b) => (remap.get(a.id) ?? a.id) - (remap.get(b.id) ?? b.id)
  );
  const groups = new Map<string, GroupedCitation>();
  for (const cite of sorted) {
    const key = cite.file_id || cite.file_name;
    const displayId = remap.get(cite.id) ?? cite.id;
    const existing = groups.get(key);
    if (existing) {
      existing.ids.push(displayId);
    } else {
      groups.set(key, {
        ids: [displayId],
        file_name: cite.file_name,
        file_id: cite.file_id,
        source_url: cite.source_url,
      });
    }
  }
  return Array.from(groups.values());
}
