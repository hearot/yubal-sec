import { api } from "./client";
import { errorMessage } from "./errors";
import type { components } from "./schema";

export type AuthStatus = components["schemas"]["AuthStatus"];
export type ApiKeyInfo = components["schemas"]["ApiKeyInfo"];
export type ApiKeyList = components["schemas"]["ApiKeyList"];
export type ApiKeyCreated = components["schemas"]["ApiKeyCreated"];

export type Result<T> =
  | { success: true; data: T }
  | { success: false; error: string };

/** Who the server thinks we are. Null when it cannot be reached. */
export async function getAuthStatus(): Promise<AuthStatus | null> {
  try {
    const { data } = await api.GET("/auth/status");
    return data ?? null;
  } catch {
    return null;
  }
}

export async function login(password: string): Promise<Result<null>> {
  try {
    const { error } = await api.POST("/auth/login", { body: { password } });
    if (error) {
      return { success: false, error: errorMessage(error, "Could not log in") };
    }
    return { success: true, data: null };
  } catch {
    return { success: false, error: "Could not reach the server" };
  }
}

export async function logout(): Promise<void> {
  try {
    await api.POST("/auth/logout");
  } catch {
    // Unreachable server: the session ends on its own
  }
}

export async function listApiKeys(): Promise<Result<ApiKeyList>> {
  try {
    const { data, error } = await api.GET("/auth/keys");
    if (error) {
      return {
        success: false,
        error: errorMessage(error, "Could not load the API keys"),
      };
    }
    return { success: true, data };
  } catch {
    return { success: false, error: "Could not reach the server" };
  }
}

export async function createApiKey(
  name: string,
): Promise<Result<ApiKeyCreated>> {
  try {
    const { data, error } = await api.POST("/auth/keys", { body: { name } });
    if (error) {
      return {
        success: false,
        error: errorMessage(error, "Could not create the API key"),
      };
    }
    return { success: true, data };
  } catch {
    return { success: false, error: "Could not reach the server" };
  }
}

export async function revokeApiKey(id: string): Promise<Result<null>> {
  try {
    const { error } = await api.DELETE("/auth/keys/{key_id}", {
      params: { path: { key_id: id } },
    });
    if (error) {
      return {
        success: false,
        error: errorMessage(error, "Could not revoke the API key"),
      };
    }
    return { success: true, data: null };
  } catch {
    return { success: false, error: "Could not reach the server" };
  }
}
