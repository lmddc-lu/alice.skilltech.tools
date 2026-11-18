// Reader for the chat streams: OpenAI-style `data:` lines plus the
// application frames the API adds (citations, the user's message as the AI
// received it, flag notice, stream error). Shared by the public chat widget
// and the room chat.

import { Citation, DebugChunk } from '../interfaces/chat-i';

export interface StreamChoice {
  delta?: { content?: string };
  finish_reason?: string | null;
}

export interface StreamFlagNotice {
  category: string;
  message_seq: number;
}

export interface StreamFrame {
  choices?: StreamChoice[];
  citations?: Citation[];
  debug_chunks?: DebugChunk[];
  sent_content?: string;
  flag?: StreamFlagNotice;
  error?: { message: string; type: string };
}

// What the end of a stream says about the answer.
export interface SseStreamEnd {
  // The model's `[DONE]` line was seen. It can come before the application
  // frames (citations), so it marks the answer as complete, not the body.
  doneMarker: boolean;
}

// Whether a frame ends the model's answer: OpenAI-style streams set a
// finish_reason ("stop", "length", ...) on their last choice.
export function isFinishFrame(frame: StreamFrame): boolean {
  return !!frame.choices?.some((choice) => !!choice.finish_reason);
}

// Reads the body to the end, calling `onFrame` for every parsed `data:` line.
// A line that is not JSON is logged and skipped so one bad frame does not
// stop the answer.
export async function readSseStream(
  response: Response,
  onFrame: (frame: StreamFrame) => void
): Promise<SseStreamEnd> {
  const reader = response.body?.getReader();
  if (!reader) {
    throw new Error('No response body');
  }
  const decoder = new TextDecoder();
  let buffer = '';
  let doneMarker = false;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const data = line.slice(6);
      if (data === '[DONE]') {
        doneMarker = true;
        continue;
      }
      let frame: StreamFrame;
      try {
        frame = JSON.parse(data) as StreamFrame;
      } catch (e) {
        console.error('Error parsing SSE data:', e);
        continue;
      }
      onFrame(frame);
    }
  }
  return { doneMarker };
}
