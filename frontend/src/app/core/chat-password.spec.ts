import { HttpErrorResponse } from '@angular/common/http';

import { CHATBOT_PASSWORD_REQUIRED, isPasswordRefusal } from './chat-password';

describe('isPasswordRefusal', () => {
  const refusal = (status: number, detail: unknown) =>
    new HttpErrorResponse({ status, error: { detail } });

  it('recognises the password code on a 403', () => {
    const detail = { code: CHATBOT_PASSWORD_REQUIRED, message: 'Incorrect chatbot password' };

    expect(isPasswordRefusal(refusal(403, detail))).toBeTrue();
  });

  it('ignores other refusals, whatever their wording', () => {
    expect(isPasswordRefusal(refusal(403, 'Chatbot is password-protected but no password is set'))).toBeFalse();
    expect(isPasswordRefusal(refusal(403, "You don't have access to this private chatbot"))).toBeFalse();
    expect(isPasswordRefusal(refusal(401, { code: CHATBOT_PASSWORD_REQUIRED }))).toBeFalse();
    expect(isPasswordRefusal(new HttpErrorResponse({ status: 403, error: null }))).toBeFalse();
  });
});
