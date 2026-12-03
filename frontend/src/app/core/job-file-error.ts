import { JobFileErrorCode } from '../interfaces/chatbot-i';

// Translation keys for the file error codes the UI explains in its own words.
const JOB_FILE_ERROR_KEYS: Record<JobFileErrorCode, string> = {
  empty_content: 'editChatbot.ingestionFailedEmptyContent',
  download_failed: 'editChatbot.ingestionFailed',
  processor_failed: 'editChatbot.ingestionFailed',
  ingestion_failed: 'editChatbot.ingestionFailed',
  ingestion_timeout: 'editChatbot.ingestionFailedTimeout',
  unsupported_format: 'editChatbot.ingestionFailedUnsupportedFormat',
};

// Translation key for a file's error code, or null when the backend's error
// message is shown as is.
export function jobFileErrorKey(
  errorCode: string | null | undefined
): string | null {
  if (!errorCode || !Object.hasOwn(JOB_FILE_ERROR_KEYS, errorCode)) {
    return null;
  }
  return JOB_FILE_ERROR_KEYS[errorCode as JobFileErrorCode];
}
