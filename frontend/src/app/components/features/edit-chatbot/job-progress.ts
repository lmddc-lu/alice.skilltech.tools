// Pure helpers for the indexing progress shown in the edit-chatbot header.
//
// The sync worker downloads every file one after another, then processes
// them one after another, so at most one file is actively worked on and
// downloaded files are a queue waiting for processing.

import { JobFile, JobFileState } from '../../../interfaces/chatbot-i';

/** Files of the running job grouped by what the user sees in the bar. */
export interface JobFileCounts {
  processed: number;
  skipped: number;
  failed: number;
  // being downloaded or processed right now
  inProgress: number;
  // downloaded and waiting for processing
  downloaded: number;
  // not downloaded yet
  waiting: number;
  // processed + skipped + failed
  done: number;
  total: number;
}

const ACTIVE_STATES: JobFileState[] = ['downloading', 'ingesting'];

export function countJobFiles(files: JobFile[]): JobFileCounts {
  const count = (states: JobFileState[]): number =>
    files.filter((f) => states.includes(f.state)).length;
  const processed = count(['ingested']);
  const skipped = count(['skipped']);
  const failed = count(['failed']);
  return {
    processed,
    skipped,
    failed,
    inProgress: count(ACTIVE_STATES),
    downloaded: count(['downloaded']),
    waiting: count(['pending']),
    done: processed + skipped + failed,
    total: files.length,
  };
}

/**
 * The file the worker is on: the last one to start processing, or, while
 * none is processing, the last one to start downloading. Null when none is.
 * The latest start wins because an older active row is one whose next
 * state has not reached the API yet, not the file being worked on.
 */
export function currentJobFile(files: JobFile[]): JobFile | null {
  // updated_at is set on every state change, so it is when the current step started
  const latestIn = (state: JobFileState): JobFile | null =>
    files
      .filter((f) => f.state === state)
      .reduce<JobFile | null>(
        (latest, f) =>
          latest === null || Date.parse(f.updated_at) > Date.parse(latest.updated_at)
            ? f
            : latest,
        null
      );
  return latestIn('ingesting') ?? latestIn('downloading');
}

// Failed and in-flight files first, so opening the list shows what matters.
const DISPLAY_ORDER: Record<JobFileState, number> = {
  failed: 0,
  ingesting: 1,
  downloading: 1,
  downloaded: 2,
  pending: 3,
  ingested: 4,
  skipped: 5,
};

/** Files sorted for the expanded list; stable within each state. */
export function sortJobFilesForDisplay(files: JobFile[]): JobFile[] {
  return [...files].sort((a, b) => DISPLAY_ORDER[a.state] - DISPLAY_ORDER[b.state]);
}

/** Translation key and params naming a duration in seconds. */
export interface DurationLabel {
  key: string;
  params: Record<string, number>;
}

export function durationLabel(totalSeconds: number): DurationLabel {
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) {
    return { key: 'editChatbot.progress.durationHours', params: { hours, minutes } };
  }
  if (minutes > 0) {
    return { key: 'editChatbot.progress.durationMinutes', params: { minutes, seconds } };
  }
  return { key: 'editChatbot.progress.durationSeconds', params: { seconds } };
}
