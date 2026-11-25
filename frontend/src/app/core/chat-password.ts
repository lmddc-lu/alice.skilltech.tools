import { HttpErrorResponse } from '@angular/common/http';

// Refusal the chatbot access, chat and file preview endpoints return for a
// password-protected chatbot when the password is missing or wrong: a 403
// whose detail carries this code. Mirrors
// api/app/services/access_service.py:CHATBOT_PASSWORD_REQUIRED.
export const CHATBOT_PASSWORD_REQUIRED = 'chatbot_password_required';

// Whether a refused request asks for the chatbot's password.
export function isPasswordRefusal(error: unknown): boolean {
  if (!(error instanceof HttpErrorResponse) || error.status !== 403) return false;
  const body = error.error as { detail?: { code?: unknown } } | null;
  return body?.detail?.code === CHATBOT_PASSWORD_REQUIRED;
}
