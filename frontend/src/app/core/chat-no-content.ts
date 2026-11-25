// Refusal the chat endpoints return for a chatbot with no content linked
// yet: a 400 whose detail carries this code. Mirrors
// api/app/services/chat_preflight.py:CHATBOT_NO_CONTENT.
export const CHATBOT_NO_CONTENT = 'chatbot_no_content';

// Whether a refused chat request is the no-content one. Reads a clone so the
// caller can still read the body for other refusals.
export async function isNoContentRefusal(response: Response): Promise<boolean> {
  if (response.status !== 400) return false;
  try {
    const body = (await response.clone().json()) as { detail?: { code?: string } };
    return body.detail?.code === CHATBOT_NO_CONTENT;
  } catch {
    return false;
  }
}
