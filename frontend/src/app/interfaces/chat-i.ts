// Message shapes shared by the public chat widget and the supervised room chat.

import { DetectedPii, PiiChoice } from '../core/pii-confirmation';

export interface Citation {
  id: number;
  file_name: string;
  file_id: string | null;
  source_url?: string | null;
  score: number | null;
  // Retrieved chunk text the LLM saw, without its section headings. Absent on
  // histories persisted before the API started sending it.
  content?: string;
  // Section path of the chunk, outermost first. Absent on histories persisted
  // before the API started sending it; their content still starts with them.
  headings?: string[];
}

// Hover card showing the chunk behind an inline citation marker. Positioned
// fixed against the viewport because the message bubble clips overflow.
export interface CitationTooltip {
  displayId: number;
  fileName: string;
  headings: string[];
  content: string;
  // Link to the cited file or web page, same target as the source chip.
  href: string;
  isWebPage: boolean;
  // Cited source, opened in the preview modal when it is a stored file.
  source: Pick<Citation, 'file_name' | 'file_id' | 'source_url'>;
  top: number;
  left: number;
  placement: 'above' | 'below';
}

export interface GroupedCitation {
  ids: number[];
  file_name: string;
  file_id: string | null;
  source_url?: string | null;
}

// Full retrieved chunk, only sent to chatbot owners / platform admins for
// debugging retrieval quality. Shown in a collapsible per-message panel.
export interface DebugChunk {
  id: number;
  content: string;
  score: number | null;
  document_id?: string | null;
  file_name: string;
  file_id: string | null;
  source_url?: string | null;
  chunk_index?: number | null;
  total_chunks?: number | null;
  headings?: string[];
}

// 'teacher' only occurs in supervised rooms: a message the teacher sent into
// the conversation, rendered distinctly from the chatbot's answers.
export type ChatMessageRole = 'user' | 'assistant' | 'teacher';

export interface ChatMessage {
  id: string;
  role: ChatMessageRole;
  content: string;
  timestamp: Date;
  citations?: Citation[];
  debugChunks?: DebugChunk[];
  // user messages only: what the PII filter found, then what the user chose.
  // A message with detections and no choice is held back, not sent yet.
  piiDetected?: DetectedPii[];
  piiChoice?: PiiChoice;
  // user messages only: the text the AI received, when the PII filter
  // replaced words with placeholders. Shown in the bubble; `content` keeps
  // the user's words (the chat widget sends them again on the next turns).
  sentContent?: string;
  // assistant messages only: translation key of a notice shown under the
  // text when the answer failed or was stopped. Never part of `content`, so
  // it is not sent back to the AI as something it said.
  notice?: string;
}
