import { useEffect, useState } from "react";
import { isNewerRelease, isReleaseTag } from "@/lib/version";

const CACHE_KEY = "yubal-version-check";
const CACHE_DURATION_MS = 6 * 60 * 60 * 1000; // 6 hours

type VersionInfo = {
  latestVersion: string;
  updateAvailable: boolean;
  releaseUrl: string;
};

type CachedData = {
  latestVersion: string;
  releaseUrl: string;
  checkedVersion: string;
  timestamp: number;
};

type GitHubRelease = {
  tag_name: string;
  html_url: string;
  draft: boolean;
  prerelease: boolean;
};

// The releases of the extension (ext-v…) are in the same repository: the
// latest of GitHub may be one of them, so look for the one of yubal-sec.
const RELEASES_URL =
  "https://api.github.com/repos/hearot/yubal-sec/releases?per_page=100";

function getCachedVersionInfo(): VersionInfo | null {
  if (!__IS_RELEASE__) {
    return null;
  }

  try {
    const cached = localStorage.getItem(CACHE_KEY);
    if (cached) {
      const parsed: CachedData = JSON.parse(cached);
      const isFresh = Date.now() - parsed.timestamp < CACHE_DURATION_MS;
      const sameVersion = parsed.checkedVersion === __VERSION__;

      if (isFresh && sameVersion) {
        return {
          latestVersion: parsed.latestVersion,
          releaseUrl: parsed.releaseUrl,
          updateAvailable: isNewerRelease(__VERSION__, parsed.latestVersion),
        };
      }
    }
  } catch {
    // Ignore cache errors
  }

  return null;
}

export function useVersionCheck(): { data: VersionInfo | null } {
  const [data, setData] = useState<VersionInfo | null>(getCachedVersionInfo);

  useEffect(() => {
    if (!__IS_RELEASE__ || data !== null) {
      return;
    }

    const controller = new AbortController();

    fetch(RELEASES_URL, {
      signal: controller.signal,
    })
      .then((res) => {
        if (!res.ok) throw new Error("Failed to fetch");
        return res.json() as Promise<GitHubRelease[]>;
      })
      .then((releases) => {
        const release = releases.find(
          (r) => !r.draft && !r.prerelease && isReleaseTag(r.tag_name),
        );
        if (!release) throw new Error("No release of yubal-sec");
        const latestVersion = release.tag_name;
        const releaseUrl = release.html_url;

        const cacheData: CachedData = {
          latestVersion,
          releaseUrl,
          checkedVersion: __VERSION__,
          timestamp: Date.now(),
        };

        try {
          localStorage.setItem(CACHE_KEY, JSON.stringify(cacheData));
        } catch {
          // Storage full or unavailable
        }

        setData({
          latestVersion,
          releaseUrl,
          updateAvailable: isNewerRelease(__VERSION__, latestVersion),
        });
      })
      .catch((err) => {
        if (err.name !== "AbortError") {
          // Fail silently for network errors
        }
      });

    return () => controller.abort();
  }, [data]);

  return { data };
}
