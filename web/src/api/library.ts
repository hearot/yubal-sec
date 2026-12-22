import { api } from "./client";
import type { components } from "./schema";

export type LibraryStatus = components["schemas"]["LibraryStatus"];
export type LibraryStats = Record<
  | "tracks"
  | "albums"
  | "artists"
  | "missing"
  | "without_cover"
  | "without_lyrics",
  number
>;

export async function libraryStatus(
  signal?: AbortSignal,
): Promise<LibraryStatus> {
  const { data } = await api.GET("/library/status", { signal });
  if (!data) throw new Error("Library status unavailable");
  return data;
}

export async function libraryStats(
  signal?: AbortSignal,
): Promise<LibraryStats> {
  const { data } = await api.GET("/library/stats", { signal });
  const { tracks, albums, artists, missing, without_lyrics, without_cover } =
    data ?? {};
  if (
    tracks == null ||
    albums == null ||
    artists == null ||
    missing == null ||
    without_lyrics == null ||
    without_cover == null
  ) {
    throw new Error("Library statistics unavailable");
  }
  return { tracks, albums, artists, missing, without_lyrics, without_cover };
}

export async function rescanLibrary(): Promise<LibraryStatus> {
  const { data } = await api.POST("/library/rescan");
  if (!data) throw new Error("Scan request failed");
  return data;
}
