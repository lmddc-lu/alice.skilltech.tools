import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import { mockStore } from '../store/mock-store';
import { libraryFilesData } from '../fixtures/library.fixture';
import { chatResponses } from '../fixtures/chat-responses.fixture';

const api = environment.apiBaseUrl;

// Name of a mock file, from the chatbot files, the library or the cited sources.
function findFileName(fileId: string): string | null {
  const stored = mockStore
    .chatbots()
    .flatMap((state) => state.files)
    .find((file) => file.id === fileId);
  if (stored) return stored.filename;
  const library = libraryFilesData.find((file) => file.id === fileId);
  if (library) return library.filename;
  const cited = Object.values(chatResponses)
    .flatMap((reply) => reply.citations ?? [])
    .find((citation) => citation.file_id === fileId);
  return cited?.file_name ?? null;
}

// One-page PDF printing a single line. Characters outside Latin-1 are
// replaced so each character is one byte and the xref offsets stay right.
function samplePdf(line: string): Uint8Array<ArrayBuffer> {
  const text = line.replace(/[^\x20-\xff]/g, '?').replace(/[\\()]/g, (c) => `\\${c}`);
  const content = `BT /F1 16 Tf 72 720 Td (${text}) Tj ET`;
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${content.length} >>\nstream\n${content}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
  ];
  const header = '%PDF-1.4\n';
  const bodies = objects.map((object, i) => `${i + 1} 0 obj\n${object}\nendobj\n`);
  const offsets = bodies.map(
    (_, i) => header.length + bodies.slice(0, i).reduce((sum, body) => sum + body.length, 0)
  );
  const xrefOffset = header.length + bodies.join('').length;
  const xref = [
    `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`,
    ...offsets.map((offset) => `${String(offset).padStart(10, '0')} 00000 n \n`),
  ].join('');
  const trailer = `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`;
  const pdf = header + bodies.join('') + xref + trailer;
  return Uint8Array.from(pdf, (c) => c.charCodeAt(0));
}

// Stand-in for the stored file: the API serves previewable types inline on
// both the preview and download routes, so one response covers them all.
function fileResponse(fileId: string): Response {
  const fileName = findFileName(fileId);
  if (!fileName) {
    return HttpResponse.json({ detail: `File ${fileId} not found` }, { status: 404 });
  }
  const line = `Aperçu fictif de ${fileName}`;
  if (fileName.toLowerCase().endsWith('.pdf')) {
    return new HttpResponse(samplePdf(line), {
      headers: {
        'Content-Type': 'application/pdf',
        'Content-Disposition': 'inline',
      },
    });
  }
  return new HttpResponse(line, {
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Content-Disposition': 'inline',
    },
  });
}

export const filePreviewHandlers = [
  http.get(`${api}/chatbots/:id/files/:fileId/preview`, ({ params }) =>
    fileResponse(params['fileId'] as string)
  ),
  http.get(`${api}/chatbots/:id/files/:fileId/download`, ({ params }) =>
    fileResponse(params['fileId'] as string)
  ),
  http.get(`${api}/rooms/:code/files/:fileId/preview`, ({ params }) =>
    fileResponse(params['fileId'] as string)
  ),
  http.get(`${api}/library/files/:fileId/download`, ({ params }) =>
    fileResponse(params['fileId'] as string)
  ),
];
