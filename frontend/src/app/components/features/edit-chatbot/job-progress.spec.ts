import { JobFile, JobFileState } from '../../../interfaces/chatbot-i';
import {
  countJobFiles,
  currentJobFile,
  durationLabel,
  sortJobFilesForDisplay,
} from './job-progress';

function jobFile(id: string, state: JobFileState, updatedAt: string): JobFile {
  return {
    id,
    external_file_id: `ext-${id}`,
    filename: `${id}.pdf`,
    state,
    error_message: null,
    error_code: null,
    created_at: '2026-10-09T10:00:00Z',
    updated_at: updatedAt,
  };
}

const FILES: JobFile[] = [
  jobFile('a', 'ingested', '2026-10-09T10:01:00Z'),
  jobFile('b', 'pending', '2026-10-09T10:00:00Z'),
  jobFile('c', 'ingesting', '2026-10-09T10:05:00Z'),
  jobFile('d', 'failed', '2026-10-09T10:02:00Z'),
  jobFile('e', 'ingesting', '2026-10-09T10:03:00Z'),
  jobFile('f', 'downloaded', '2026-10-09T10:04:00Z'),
  jobFile('h', 'downloading', '2026-10-09T10:02:30Z'),
  jobFile('g', 'skipped', '2026-10-09T10:01:00Z'),
];

describe('job progress helpers', () => {
  it('groups file states into what the bar shows', () => {
    expect(countJobFiles(FILES)).toEqual({
      processed: 1,
      skipped: 1,
      failed: 1,
      inProgress: 3,
      downloaded: 1,
      waiting: 1,
      done: 3,
      total: 8,
    });
  });

  it('picks the file processed last, over an older download still shown as active', () => {
    // h (downloading since 10:02:30) is a row whose next state is late
    expect(currentJobFile(FILES)?.id).toBe('c');
  });

  it('picks the latest download while no file is processing', () => {
    const downloads = [
      jobFile('x', 'downloading', '2026-10-09T10:00:01Z'),
      jobFile('y', 'downloading', '2026-10-09T10:00:03Z'),
      jobFile('z', 'downloaded', '2026-10-09T10:00:04Z'),
    ];
    expect(currentJobFile(downloads)?.id).toBe('y');
    expect(currentJobFile([FILES[0]!, FILES[5]!])).toBeNull();
  });

  it('lists failed and active files first, keeping the order within a state', () => {
    expect(sortJobFilesForDisplay(FILES).map((f) => f.id)).toEqual([
      'd', 'c', 'e', 'h', 'f', 'b', 'a', 'g',
    ]);
  });

  it('names durations in seconds, minutes or hours', () => {
    expect(durationLabel(45)).toEqual({
      key: 'editChatbot.progress.durationSeconds',
      params: { seconds: 45 },
    });
    expect(durationLabel(200)).toEqual({
      key: 'editChatbot.progress.durationMinutes',
      params: { minutes: 3, seconds: 20 },
    });
    expect(durationLabel(3900)).toEqual({
      key: 'editChatbot.progress.durationHours',
      params: { hours: 1, minutes: 5 },
    });
  });
});
