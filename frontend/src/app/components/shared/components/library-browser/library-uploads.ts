import {
  LibraryUploadErrorCode,
  LibraryUploadFailure,
} from '../../../../interfaces/library-i';

// Matched by extension because browsers report unreliable MIME types
// (H5P is just a zip, .md often comes as ""). Mirrors the API
// FileUploadManager.supported_extensions.
const ACCEPTED_EXTENSIONS = [
  '.pdf',
  '.docx',
  '.dotx',
  '.docm',
  '.dotm',
  '.pptx',
  '.potx',
  '.ppsx',
  '.pptm',
  '.potm',
  '.ppsm',
  '.xlsx',
  '.xlsm',
  '.xltx',
  '.xltm',
  '.html',
  '.htm',
  '.xhtml',
  '.md',
  '.markdown',
  '.txt',
  '.text',
  '.qmd',
  '.rmd',
  '.adoc',
  '.asciidoc',
  '.asc',
  '.png',
  '.jpg',
  '.jpeg',
  '.tif',
  '.tiff',
  '.bmp',
  '.webp',
  '.gif',
  '.csv',
  '.tex',
  '.h5p',
  '.zip',
];
const MAX_FILE_BYTES = 100 * 1024 * 1024;

// `accept` attribute of the file picker
export const ACCEPTED_FILE_INPUT = ACCEPTED_EXTENSIONS.join(',');

// Translation keys for the upload error codes the API returns.
export const UPLOAD_ERROR_KEYS: Record<LibraryUploadErrorCode, string> = {
  not_course_package: 'library.notCoursePackage',
  storage_limit_reached: 'library.storageLimitReached',
};

export interface UploadCheck {
  valid: File[];
  rejected: LibraryUploadFailure[];
}

// Translated reasons given for a rejected file.
export interface UploadRejectionMessages {
  unsupportedType: string;
  fileTooLarge: string;
}

// Splits picked files into the ones the library accepts and the rejected
// ones with their reason.
export function checkUploads(
  files: File[],
  messages: UploadRejectionMessages
): UploadCheck {
  const rejected: LibraryUploadFailure[] = [];
  const valid = files.filter((file) => {
    const lowerName = file.name.toLowerCase();
    const hasValidExtension = ACCEPTED_EXTENSIONS.some((ext) =>
      lowerName.endsWith(ext)
    );
    if (!hasValidExtension) {
      rejected.push({
        filename: file.name,
        error: messages.unsupportedType,
        error_code: null,
      });
      return false;
    }
    if (file.size > MAX_FILE_BYTES) {
      rejected.push({
        filename: file.name,
        error: messages.fileTooLarge,
        error_code: null,
      });
      return false;
    }
    return true;
  });
  return { valid, rejected };
}
