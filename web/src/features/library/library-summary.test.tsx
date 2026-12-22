import { expect, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { LibrarySummary } from "./library-summary";

test("the index is still useful with library scanning disabled", () => {
  const html = renderToStaticMarkup(
    <LibrarySummary
      status={{
        enabled: false,
        pending: false,
        status: "disabled",
        revision: 0,
      }}
      stats={{
        tracks: 43,
        albums: 3,
        artists: 2,
        missing: 0,
        without_lyrics: 1,
        without_cover: 6,
      }}
      onRescan={() => {}}
      requesting={false}
    />,
  );
  expect(html).toContain("43 tracks");
  expect(html).toContain("1 without lyrics");
  expect(html).toContain("6 without cover art");
  expect(html).not.toContain("Rescan");
});

test("a pending scan disables duplicate requests", () => {
  const html = renderToStaticMarkup(
    <LibrarySummary
      status={{ enabled: true, pending: true, status: "scanning", revision: 4 }}
      stats={null}
      onRescan={() => {}}
      requesting={false}
    />,
  );
  expect(html).toContain("Scanning");
  expect(html).toContain("Rescan");
  expect(html).toContain("disabled");
});

test("a scan outage leaves the index visible without offering a rescan", () => {
  const html = renderToStaticMarkup(
    <LibrarySummary
      status={null}
      stats={{
        tracks: 1,
        albums: 1,
        artists: 1,
        missing: 0,
        without_lyrics: 0,
        without_cover: 0,
      }}
      onRescan={() => {}}
      requesting={false}
    />,
  );
  expect(html).toContain("1 track");
  expect(html).toContain("Scan status unavailable");
  expect(html).not.toContain("Rescan");
});
