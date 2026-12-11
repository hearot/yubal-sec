export type ApiResponse<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error: string; message: string };

// Requests that make yubal call YouTube (info, subscriptions) can take a while.
const DEFAULT_TIMEOUT_MS = 30_000;
const HEALTH_TIMEOUT_MS = 8_000;

/** Where yubal is, and the API key it asks for when it has a login. */
export type Server = { url: string; apiKey?: string | null };

async function request<T>(
  server: Server,
  path: string,
  init?: RequestInit,
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<ApiResponse<T>> {
  try {
    const headers = new Headers(init?.headers);
    if (server.apiKey) headers.set("Authorization", `Bearer ${server.apiKey}`);
    // Without a timeout an unreachable host keeps the popup waiting for the
    // TCP timeout, which can be minutes.
    const res = await fetch(`${server.url}${path}`, {
      ...init,
      headers,
      // The key is all this extension identifies itself with: never the
      // cookies of a session the user may have open on the server.
      credentials: "omit",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (res.ok) {
      const data = await res.json();
      return { ok: true, data };
    }
    let error = "unknown_error";
    let message = res.statusText;
    try {
      const body = await res.json();
      error = body.error ?? error;
      message = body.message ?? body.detail ?? message;
    } catch {
      // response wasn't JSON
    }
    return { ok: false, status: res.status, error, message };
  } catch {
    return {
      ok: false,
      status: 0,
      error: "network_error",
      message: "Could not connect to server",
    };
  }
}

export function createJob(server: Server, tabUrl: string) {
  return request(server, "/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url: tabUrl }),
  });
}

export function createSubscription(server: Server, tabUrl: string) {
  return request(server, "/api/subscriptions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url: tabUrl }),
  });
}

export type Access =
  | { ok: true }
  | { ok: false; reason: "unreachable" | "key_required" | "key_invalid" };

type AuthStatus = { auth_enabled: boolean; authenticated: boolean };

/**
 * Whether the server is there and lets this extension in.
 *
 * A server with a login says so at /api/auth/status. One without that
 * endpoint is a yubal that has no login at all (upstream, or an older
 * version): reachable is then all there is to check.
 */
export async function checkAccess(server: Server): Promise<Access> {
  const status = await request<AuthStatus>(
    server,
    "/api/auth/status",
    undefined,
    HEALTH_TIMEOUT_MS,
  );
  if (status.ok && typeof status.data?.authenticated === "boolean") {
    if (status.data.authenticated) return { ok: true };
    return {
      ok: false,
      reason: server.apiKey ? "key_invalid" : "key_required",
    };
  }

  // No such endpoint (a 404, or the page of the web interface in its
  // place): a yubal without a login, if it is a yubal at all.
  const health = await request(
    server,
    "/api/health",
    undefined,
    HEALTH_TIMEOUT_MS,
  );
  return health.ok ? { ok: true } : { ok: false, reason: "unreachable" };
}

export type ContentInfo = {
  title: string;
  artist: string;
  kind: "album" | "playlist" | "track";
  year: number | null;
  track_count: number | null;
  thumbnail_url: string | null;
};

export function getContentInfo(server: Server, url: string) {
  return request<ContentInfo>(
    server,
    `/api/info?url=${encodeURIComponent(url)}`,
  );
}
