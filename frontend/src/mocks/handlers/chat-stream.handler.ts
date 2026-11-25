import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import { mockStore } from '../store/mock-store';
import { pickReplyFromFixture } from '../fixtures/chat-responses.fixture';
import { chatbotHasSources } from '../fixtures/library.fixture';

const api = environment.apiBaseUrl;

interface ChatMessage {
  role: string;
  content: string;
  pii_choice: 'mask' | 'keep' | null;
}

interface ChatStreamRequest {
  messages: ChatMessage[];
  password?: string;
}

// Emails and long numbers stand in for what the real filter detects.
const PII_LIKE = /\S+@\S+|\b\d{4,}\b/g;

function sseFrame(payload: unknown): string {
  return `data: ${JSON.stringify(payload)}\n\n`;
}

export const chatStreamHandler = http.post(
  `${api}/chatbots/:id/chat/stream`,
  async ({ params, request }) => {
    const body = (await request.json()) as ChatStreamRequest;
    const chatbot = mockStore.getChatbot(params['id'] as string);
    // Mirror the backend: a chatbot with no linked source cannot answer.
    if (!chatbotHasSources()) {
      return HttpResponse.json(
        { detail: { code: 'chatbot_no_content', message: 'This chatbot has no content sources linked yet' } },
        { status: 400 }
      );
    }
    const citeSources = chatbot?.cite_sources ?? false;
    const last = body.messages[body.messages.length - 1];
    const lastMessage = last?.content ?? '';

    // Mirror the backend: with the PII filter on, a message that looks like
    // it carries personal data is refused until the user picked mask or keep.
    const piiLike = lastMessage.match(PII_LIKE) ?? [];
    if (chatbot?.pii_filter_enabled && piiLike.length > 0 && !last?.pii_choice) {
      return HttpResponse.json(
        {
          detail: {
            code: 'pii_confirmation_required',
            detected: piiLike.map((surface) => ({ type: 'PII', surface })),
          },
        },
        { status: 409 }
      );
    }
    const reply = pickReplyFromFixture(lastMessage, citeSources);

    const encoder = new TextEncoder();
    const stream = new ReadableStream({
      start(controller) {
        let i = 0;
        const signal = request.signal;
        const abort = () => {
          try {
            controller.close();
          } catch {
            /* already closed */
          }
        };
        signal.addEventListener('abort', abort);

        // A masked message: send it back as the AI received it, so the
        // bubble shows its placeholders.
        if (chatbot?.pii_filter_enabled && piiLike.length > 0 && last?.pii_choice === 'mask') {
          let n = 0;
          const sentContent = lastMessage.replace(PII_LIKE, () => `[PII_${++n}]`);
          controller.enqueue(encoder.encode(sseFrame({ sent_content: sentContent })));
        }

        const tick = () => {
          if (signal.aborted) return;
          if (i < reply.tokens.length) {
            controller.enqueue(
              encoder.encode(
                sseFrame({
                  choices: [{ delta: { content: reply.tokens[i] } }],
                })
              )
            );
            i++;
            setTimeout(tick, 30);
            return;
          }
          if (reply.citations && reply.citations.length > 0) {
            controller.enqueue(
              encoder.encode(sseFrame({ citations: reply.citations }))
            );
          }
          controller.enqueue(
            encoder.encode(
              sseFrame({ choices: [{ delta: {}, finish_reason: 'stop' }] })
            )
          );
          signal.removeEventListener('abort', abort);
          controller.close();
        };
        tick();
      },
    });

    return new HttpResponse(stream, {
      headers: {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache',
      },
    });
  }
);
