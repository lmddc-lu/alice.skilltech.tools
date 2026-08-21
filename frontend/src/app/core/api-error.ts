import { HttpErrorResponse } from '@angular/common/http';

/**
 * Error payload returned by the API on a failed request.
 * Both fields are optional because non-API failures (network, proxy) reach the
 * same handlers without a structured body.
 */
export interface ApiErrorBody {
  error?: string;
  error_code?: string;
}

const isApiErrorBody = (value: unknown): value is ApiErrorBody =>
  typeof value === 'object' && value !== null;

/** Structured API error body, or null when the failure carries no API payload. */
export const getApiErrorBody = (error: unknown): ApiErrorBody | null => {
  if (!(error instanceof HttpErrorResponse)) return null;
  return isApiErrorBody(error.error) ? error.error : null;
};

/** Human-readable message from any thrown value, or null when there is none. */
export const getErrorMessage = (error: unknown): string | null => {
  const body = getApiErrorBody(error);
  if (body?.error) return body.error;
  if (error instanceof Error && error.message) return error.message;
  return null;
};
