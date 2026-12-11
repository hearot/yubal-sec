import { describe, expect, test } from "bun:test";

// The client reads the base path of the page when it is loaded
globalThis.document ??= { baseURI: "http://localhost/" } as Document;
const { isLoginRequired } = await import("./client");

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("isLoginRequired", () => {
  test("true when the server asks for a login", async () => {
    const response = json(401, { error: "login_required", message: "…" });

    expect(await isLoginRequired(response)).toBe(true);
    // The caller can still read the answer
    expect(await response.json()).toHaveProperty("error", "login_required");
  });

  test("false when it is YouTube that wants cookies", async () => {
    const response = json(401, { error: "authentication_required" });

    expect(await isLoginRequired(response)).toBe(false);
  });

  test("false for a wrong password", async () => {
    expect(
      await isLoginRequired(json(401, { error: "invalid_credentials" })),
    ).toBe(false);
  });

  test("false for other statuses and for answers that are not JSON", async () => {
    expect(await isLoginRequired(json(200, { error: "login_required" }))).toBe(
      false,
    );
    expect(await isLoginRequired(json(403, { error: "login_required" }))).toBe(
      false,
    );
    expect(
      await isLoginRequired(new Response("<html>401</html>", { status: 401 })),
    ).toBe(false);
  });
});
