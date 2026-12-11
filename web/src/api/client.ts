import createClient, { type Middleware } from "openapi-fetch";
import { basePath } from "@/lib/base-path";
import type { paths } from "./schema";

export const api = createClient<paths>({
  baseUrl: `${basePath}/api`,
});

type Listener = () => void;
const loginRequiredListeners = new Set<Listener>();

/**
 * Be told when the server answers that the session is gone (logged out
 * elsewhere, expired). Returns the function that stops the listening.
 */
export function onLoginRequired(listener: Listener): () => void {
  loginRequiredListeners.add(listener);
  return () => loginRequiredListeners.delete(listener);
}

export function notifyLoginRequired(): void {
  for (const listener of loginRequiredListeners) listener();
}

/**
 * True for the answer of a server that wants a login. Told by the error code,
 * not by the status: 401 is also what the server answers when YouTube wants
 * cookies ("authentication_required"), which is no reason to log out.
 */
export async function isLoginRequired(response: Response): Promise<boolean> {
  if (response.status !== 401) return false;
  try {
    const body: unknown = await response.clone().json();
    return (
      typeof body === "object" &&
      body !== null &&
      (body as { error?: unknown }).error === "login_required"
    );
  } catch {
    return false;
  }
}

const sessionWatcher: Middleware = {
  async onResponse({ response }) {
    if (await isLoginRequired(response)) notifyLoginRequired();
    return response;
  },
};

api.use(sessionWatcher);
