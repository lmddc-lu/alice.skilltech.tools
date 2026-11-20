import {
  IndexManifest,
  IndexStatusRow,
} from '../../../../services/admin/admin.service';

// Groups of manifest fields, named the way the admin page shows a change.
const MANIFEST_GROUPS: { label: string; differs: (a: IndexManifest, b: IndexManifest) => boolean }[] = [
  {
    label: 'embedding',
    differs: (a, b) =>
      a.embedding_model !== b.embedding_model ||
      a.embedding_dim !== b.embedding_dim ||
      a.distance !== b.distance,
  },
  {
    label: 'sparse',
    differs: (a, b) =>
      a.sparse_model !== b.sparse_model ||
      JSON.stringify(a.sparse_bm25) !== JSON.stringify(b.sparse_bm25),
  },
  {
    label: 'chunker',
    differs: (a, b) =>
      a.chunker_tokenizer !== b.chunker_tokenizer ||
      a.chunker_max_tokens !== b.chunker_max_tokens,
  },
  {
    label: 'schema',
    differs: (a, b) => a.schema_version !== b.schema_version,
  },
];

// Which parts of a built manifest differ from the desired one.
export function changedGroups(
  built: IndexManifest,
  desired: IndexManifest
): string[] {
  return MANIFEST_GROUPS.filter((group) => group.differs(built, desired)).map(
    (group) => group.label
  );
}

// One-line description of a manifest for table cells.
export function manifestSummary(manifest: IndexManifest): string {
  return [
    manifest.embedding_model,
    `${manifest.embedding_dim}d`,
    manifest.sparse_model ?? 'dense only',
    `${manifest.chunker_max_tokens} tokens`,
    `v${manifest.schema_version}`,
  ].join(' · ');
}

// A row can be migrated when it is not current and no job runs on it:
// starting a reindex would cancel that job.
export function isMigratable(row: IndexStatusRow): boolean {
  return row.state !== 'current' && row.active_job_id === null;
}

// Whether a chatbot of the row was used within the last `hours` hours.
export function usedWithin(
  row: IndexStatusRow,
  hours: number,
  now: number
): boolean {
  if (row.last_chat_at === null) return false;
  return now - new Date(row.last_chat_at).getTime() < hours * 3600 * 1000;
}
