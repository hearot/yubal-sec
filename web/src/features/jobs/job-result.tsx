import type { Job } from "@/api/jobs";
import { Button, buttonVariants } from "@heroui/react";
import { ExternalLinkIcon, RotateCcwIcon } from "lucide-react";
import { useState } from "react";

type Props = {
  job: Pick<
    Job,
    | "id"
    | "status"
    | "outcome"
    | "download_stats"
    | "playlist_preserved"
    | "retryable_tracks"
    | "library_changes"
    | "library_import"
  >;
  onRetry: (id: string) => Promise<void>;
};

function playlistLink(url: string | null) {
  if (
    !url ||
    !/^https?:\/\/[a-zA-Z0-9._:/#[\]-]+$/.test(url) ||
    url.includes("..")
  )
    return;
  try {
    const parsed = new URL(url);
    if (
      parsed.pathname.endsWith("/app/") &&
      /^#\/playlist\/[a-zA-Z0-9_-]+\/show$/.test(parsed.hash)
    )
      return parsed.href;
  } catch {
    return;
  }
}

function describeImport(state: Job["library_import"]) {
  switch (state?.status) {
    case "pending":
      return "Library scan pending";
    case "scanning":
      return "Scanning library…";
    case "failed":
      return "Library scan failed";
    case "scanned":
      return "Library scanned";
    case "verified": {
      const count = state.verified_tracks;
      return count == null
        ? "Playlist verified"
        : `${count} ${count === 1 ? "track" : "tracks"} verified`;
    }
  }
}

function describeChanges(changes: Job["library_changes"]) {
  if (!changes) return "";
  const { audio, playlists, covers, lyrics, metadata } = changes;
  return [
    audio && `${audio} audio file${audio === 1 ? "" : "s"}`,
    playlists && `${playlists} playlist${playlists === 1 ? "" : "s"}`,
    covers && `${covers} cover${covers === 1 ? "" : "s"}`,
    lyrics && `${lyrics} lyrics file${lyrics === 1 ? "" : "s"}`,
    metadata && `${metadata} metadata update${metadata === 1 ? "" : "s"}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

function describePartial(stats: Job["download_stats"]) {
  if (!stats) return "Partial download";
  const {
    file_exists,
    not_requested: _notRequested,
    ...other
  } = stats.skipped_by_reason ?? {};
  const skipped = Object.values(other).reduce((sum, count) => sum + count, 0);
  return [
    "Partial download",
    stats.success && `${stats.success} downloaded`,
    file_exists && `${file_exists} already present`,
    skipped && `${skipped} skipped`,
    stats.failed && `${stats.failed} failed`,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function JobResult({ job, onRetry }: Props) {
  const [retrying, setRetrying] = useState(false);
  const state = job.library_import;
  const link =
    state?.status === "verified" ? playlistLink(state.url) : undefined;
  const partial =
    job.outcome === "partial" ||
    (job.status === "completed" && !!job.download_stats?.failed);
  const changes = describeChanges(job.library_changes);
  const scan = describeImport(state);
  const canRetry = job.retryable_tracks > 0;
  if (!partial && !changes && !scan && !job.playlist_preserved && !canRetry)
    return null;

  async function retry() {
    setRetrying(true);
    try {
      await onRetry(job.id);
    } finally {
      setRetrying(false);
    }
  }
  return (
    <div className="border-separator flex flex-wrap items-center justify-between gap-2 border-t pt-2">
      <div className="text-muted min-w-0 space-y-1 text-xs" role="status">
        {partial && (
          <p className="font-medium text-amber-700 dark:text-amber-300">
            {describePartial(job.download_stats)}
          </p>
        )}
        {job.playlist_preserved && <p>Previous playlist preserved</p>}
        {changes && <p>Updated · {changes}</p>}
        {scan && (
          <p
            className={
              state?.status === "failed"
                ? "text-danger"
                : state?.status === "verified"
                  ? "text-secondary"
                  : undefined
            }
          >
            {scan}
          </p>
        )}
      </div>
      {(canRetry || link) && (
        <div className="flex flex-wrap gap-1">
          {canRetry && (
            <Button
              size="sm"
              variant="secondary"
              isPending={retrying}
              onPress={retry}
            >
              <RotateCcwIcon size={14} /> Retry failed ({job.retryable_tracks})
            </Button>
          )}
          {link && (
            <a
              className={buttonVariants({ size: "sm", variant: "ghost" })}
              href={link}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open in Navidrome <ExternalLinkIcon size={14} />
            </a>
          )}
        </div>
      )}
    </div>
  );
}
