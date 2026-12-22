import { expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import type { Job } from "@/api/jobs";
import { JobCard } from "./job-card";
import { JobResult } from "./job-result";

const link = "https://music.example/subpath/app/#/playlist/a-b_3/show";
const completed = {
  id: "job",
  status: "completed",
  outcome: "partial",
  download_stats: { success: 2, failed: 1 },
  playlist_preserved: true,
  retryable_tracks: 1,
  library_changes: {
    audio: 2,
    playlists: 0,
    covers: 1,
    lyrics: 1,
    metadata: 0,
  },
  library_import: { status: "verified", verified_tracks: 2, url: link },
} as const;

test("a missing cover shows a music icon and an invalid source has no link", () => {
  const job = {
    ...completed,
    url: "javascript:alert(1)",
    content_info: null,
  } as Job;
  const html = renderToStaticMarkup(
    <JobCard job={job} onRetry={async () => {}} />,
  );
  expect(html).toContain("lucide-music");
  expect(html).not.toContain('aria-label="Open source"');
});

test("partial downloads distinguish file changes, preserved lists and verified imports", () => {
  const html = renderToStaticMarkup(
    <JobResult job={completed} onRetry={async () => {}} />,
  );
  expect(html).toContain("Partial download");
  expect(html).toContain("Previous playlist preserved");
  expect(html).toContain("2 audio files");
  expect(html).toContain("2 tracks verified");
  expect(html).toContain("Retry failed");
  expect(html).toContain(`href="${link}"`);
  expect(html).toContain('rel="noopener noreferrer"');
});

test("a partial result distinguishes skipped tracks from existing files", () => {
  const job = {
    ...completed,
    library_import: null,
    download_stats: {
      success: 0,
      failed: 0,
      skipped_by_reason: {
        file_exists: 3,
        not_requested: 5,
        region_unavailable: 2,
      },
    },
  };
  const html = renderToStaticMarkup(
    <JobResult job={job} onRetry={async () => {}} />,
  );
  expect(html).toContain("3 already present");
  expect(html).toContain("2 skipped");
  expect(html).not.toContain("0 failed");
});

test("an unverified import or an unsafe URL never renders an external link", () => {
  for (const url of [
    "javascript:alert(1)",
    "https://name:password@music.example/app/#/playlist/id/show",
    link + "?token=bad",
    "//example.com/app/#/playlist/x/show",
    "https://music.example/app/#/playlist/../show",
    "https://music.example:99999/app/#/playlist/id/show",
    "https://music.example/app/#/other/id/show",
    "https://music.example/app/#/playlist/id/show?token=bad",
    "https://music.example/app/#/playlist/id/show\n",
    link,
  ]) {
    const job = {
      ...completed,
      retryable_tracks: 0,
      library_import: {
        ...completed.library_import,
        url,
        status: url === link ? ("scanned" as const) : ("verified" as const),
      },
    };
    const html = renderToStaticMarkup(
      <JobResult job={job} onRetry={async () => {}} />,
    );
    expect(html).not.toContain("href=");
    expect(html).not.toContain("Retry failed");
    if (url === link) expect(html).not.toContain("verified");
  }
});
