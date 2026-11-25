// Mirror of the API setting CHATBOT_PERSONA_MAX_CHARS (core/config.py), sized
// so the prompt fits the context window of the served LLM.
export const PERSONA_MAX_CHARS = 40_000;

// Number of prompt suggestions an owner can set on a chatbot or a session;
// mirror of MAX_PROMPT_SUGGESTIONS (api routes/chatbots/schemas.py).
export const MAX_PROMPT_SUGGESTIONS = 10;

// Length of one prompt suggestion; mirror of PROMPT_SUGGESTION_MAX_CHARS
// (api routes/chatbots/schemas.py).
export const PROMPT_SUGGESTION_MAX_CHARS = 150;

// Mirror of the API limit OPENING_QUESTION_MAX_CHARS (routes/chatbots/schemas.py).
export const OPENING_QUESTION_MAX_CHARS = 500;
