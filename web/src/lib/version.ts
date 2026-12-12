// Releases of yubal-sec are tagged after the yubal they are based on, with
// "-sec" after it: v0.11.0-sec, then v0.11.0-sec.1, v0.11.0-sec.2… for the
// releases of yubal-sec alone between two of yubal.
const RELEASE_TAG = /^v?(\d+)\.(\d+)\.(\d+)-sec(?:\.(\d+))?$/;

/** The parts of a release tag, or null for a tag that is not one. */
function parseReleaseTag(tag: string): number[] | null {
  const match = RELEASE_TAG.exec(tag);
  if (!match) return null;
  const [, major, minor, patch, revision] = match;
  return [major, minor, patch, revision ?? "0"].map(Number);
}

/** Whether a tag is the one of a release of yubal-sec (not of its extension). */
export function isReleaseTag(tag: string): boolean {
  return parseReleaseTag(tag) !== null;
}

/** Whether the release tagged latest comes after the one tagged current. */
export function isNewerRelease(current: string, latest: string): boolean {
  const currentParts = parseReleaseTag(current);
  const latestParts = parseReleaseTag(latest);
  if (!currentParts || !latestParts) return false;

  for (const [i, latestPart] of latestParts.entries()) {
    const currentPart = currentParts[i] ?? 0;
    if (latestPart !== currentPart) return latestPart > currentPart;
  }
  return false;
}
