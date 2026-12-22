import { expect, test } from "bun:test";
import type { Middleware } from "openapi-fetch";

import { api } from "./test-client";
const { retryJob } = await import("./jobs");
const { addSubscription, updateSubscription } = await import("./subscriptions");
const { libraryStatus, libraryStats, rescanLibrary } =
  await import("./library");

test("library reads stay on Yubal and only rescan makes a POST", async () => {
  const pending = {
    enabled: true,
    revision: 3,
    status: "pending",
    pending: true,
  };
  const stats = {
    tracks: 15,
    albums: 3,
    artists: 2,
    missing: 1,
    without_lyrics: 7,
    without_cover: 0,
  };
  const server: Middleware = {
    onRequest({ request }) {
      switch (`${request.method} ${new URL(request.url).pathname}`) {
        case "GET /api/library/status":
          return Response.json({ enabled: false, status: "disabled" });
        case "GET /api/library/stats":
          return Response.json(stats);
        case "POST /api/library/rescan":
          return Response.json(pending, { status: 202 });
        default:
          throw new Error("Unexpected request");
      }
    },
  };
  api.use(server);
  try {
    expect(await libraryStatus()).toMatchObject({ enabled: false });
    expect(await libraryStats()).toEqual(stats);
    expect(await rescanLibrary()).toEqual(pending);
  } finally {
    api.eject(server);
  }
});

test("retry uses the original job ID and returns the new ID", async () => {
  const server: Middleware = {
    onRequest({ request }) {
      expect(request.url).toEndWith("/api/jobs/previous/retry");
      expect(request.method).toBe("POST");
      return Response.json({ id: "new" }, { status: 201 });
    },
  };
  api.use(server);
  try {
    expect(await retryJob("previous")).toEqual({ success: true, jobId: "new" });
  } finally {
    api.eject(server);
  }
});

test("smart playlists are selected on creation and removed without changing auto-sync", async () => {
  const url = "https://music.youtube.com/playlist?list=PLExample";
  const requests: unknown[] = [];
  const server: Middleware = {
    async onRequest({ request }) {
      requests.push([
        request.method,
        new URL(request.url).pathname,
        await request.json(),
      ]);
      return Response.json({ id: "subscription" });
    },
  };
  api.use(server);
  try {
    await addSubscription(url, 20, ["never_played", "favorites"]);
    await updateSubscription("subscription", { smart_playlists: [] });
    expect(requests).toEqual([
      [
        "POST",
        "/api/subscriptions",
        { url, max_items: 20, smart_playlists: ["never_played", "favorites"] },
      ],
      ["PATCH", "/api/subscriptions/subscription", { smart_playlists: [] }],
    ]);
  } finally {
    api.eject(server);
  }
});
