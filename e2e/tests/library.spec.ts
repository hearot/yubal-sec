import { expect, test } from "@playwright/test";

const playlist = "https://music.example.org/app/#/playlist/mix/show";

for (const width of [390, 1280]) {
  test("library actions and partial results at " + width + "px", async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const job = {
      id: "partial",
      url: "https://music.youtube.com/playlist?list=PLabcde",
      content_info: {
        title: "Morning playlist",
        artist: "The Harbour",
        kind: "playlist",
        track_count: 7,
        audio_codec: "OPUS",
      },
      status: "completed",
      created_at: "2026-03-17T10:01:00Z",
      completed_at: "2026-03-17T10:02:00Z",
      source: "manual",
      progress: 100,
      outcome: "partial",
      retryable_tracks: 1,
      playlist_preserved: true,
      download_stats: { success: 0, failed: 1, skipped_by_reason: { file_exists: 6 } },
      library_changes: { audio: 0, covers: 0, metadata: 0, lyrics: 1, playlists: 0 },
      library_import: { status: "pending" },
    };
    const verified = {
      ...job,
      id: "verified",
      content_info: { ...job.content_info, title: "Night train" },
      outcome: "complete",
      retryable_tracks: 0,
      playlist_preserved: false,
      download_stats: { success: 7, failed: 0, skipped_by_reason: {} },
      library_changes: { audio: 7, covers: 1, metadata: 7, lyrics: 4, playlists: 1 },
      library_import: { status: "verified", url: playlist, verified_tracks: 7 },
    };
    await page.route("**/api/jobs/sse", (route) =>
      route.fulfill({
        contentType: "text/event-stream",
        body: "data: " + JSON.stringify({ type: "snapshot", jobs: [job, verified] }) + "\n\n",
      }),
    );
    await page.route("**/api/library/status", (route) =>
      route.fulfill({
        json: { enabled: true, status: "scanned", pending: false, revision: 1 },
      }),
    );
    await page.route("**/api/library/stats", (route) =>
      route.fulfill({
        json: {
          tracks: 65,
          artists: 12,
          albums: 9,
          missing: 0,
          without_cover: 1,
          without_lyrics: 2,
        },
      }),
    );
    await page.route("**/api/jobs/partial/retry", (route) =>
      route.fulfill({ json: { id: "retry" } }),
    );
    await page.goto("./");
    await expect(page.getByText(/Partial download/)).toBeVisible();
    await expect(page.getByText("7 tracks verified")).toBeVisible();
    await expect(page.getByRole("link", { name: /Open in Navidrome/ })).toHaveAttribute(
      "href",
      playlist,
    );
    await expect(page.getByRole("button", { name: /Rescan/ })).toBeVisible();
    await expect(page.getByText(/65 tracks/)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("library.png"), fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    const retried = page.waitForRequest("**/api/jobs/partial/retry");
    await page.getByRole("button", { name: /Retry failed/ }).click();
    expect((await retried).method()).toBe("POST");
  });
}

test("smart playlist settings persist on mobile", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const subscription = {
    id: "c7779002-52c0-4546-a46b-8147b0677a11",
    name: "Morning playlist",
    url: "https://music.youtube.com/playlist?list=PLabcde",
    enabled: true,
    created_at: "2026-03-17T10:01:00Z",
    smart_playlists: ["favorites"],
  };
  await page.route("**/api/subscriptions", (route) =>
    route.fulfill({ json: { items: [subscription] } }),
  );
  const endpoint = "**/api/subscriptions/" + subscription.id;
  await page.route(endpoint, (route) =>
    route.fulfill({ json: { ...subscription, ...route.request().postDataJSON() } }),
  );
  await page.goto("./playlists");
  const edit = page.getByRole("button", { name: /Edit smart playlists for Morning playlist/ });
  await expect(page.getByRole("button", { name: "Sync now", exact: true })).toBeInViewport();
  await expect(page.getByRole("button", { name: "Delete playlist" })).toBeInViewport();
  await edit.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Favorites")).toBeChecked();
  await dialog.getByLabel("Rediscover").check();
  await page.screenshot({ path: testInfo.outputPath("presets.png") });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const updated = page.waitForRequest(endpoint);
  await dialog.getByRole("button", { name: "Save" }).click();
  const request = await updated;
  expect(request.method()).toBe("PATCH");
  expect(request.postDataJSON()).toEqual({ smart_playlists: ["favorites", "rediscover"] });
  await expect(dialog).toBeHidden();
  await edit.click();
  await expect(dialog.getByLabel("Rediscover")).toBeChecked();
});
