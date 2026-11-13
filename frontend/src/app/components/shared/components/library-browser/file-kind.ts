// Kind of a library file, which picks the icon of its row.
export type FileKind = 'slides' | 'spreadsheet' | 'image' | 'package' | 'document';

// Matched by extension, like the upload checks in library-uploads.ts,
// because stored MIME types come from the browser and are unreliable.
const KIND_BY_EXTENSION = new Map<string, FileKind>(Object.entries({
  pptx: 'slides',
  potx: 'slides',
  ppsx: 'slides',
  pptm: 'slides',
  potm: 'slides',
  ppsm: 'slides',
  xlsx: 'spreadsheet',
  xlsm: 'spreadsheet',
  xltx: 'spreadsheet',
  xltm: 'spreadsheet',
  csv: 'spreadsheet',
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  tif: 'image',
  tiff: 'image',
  bmp: 'image',
  webp: 'image',
  gif: 'image',
  zip: 'package',
  h5p: 'package',
} satisfies Record<string, FileKind>));

// Every extension not listed above (PDF, Word, HTML, text...) is a document.
export function fileKind(filename: string): FileKind {
  const dot = filename.lastIndexOf('.');
  const extension = dot === -1 ? '' : filename.slice(dot + 1).toLowerCase();
  return KIND_BY_EXTENSION.get(extension) ?? 'document';
}
