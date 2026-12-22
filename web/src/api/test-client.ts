// Bun's Request has no page origin against which to resolve relative URLs.
const original = globalThis.Request;
const page = "http://localhost/";
globalThis.document = { baseURI: page } as Document;
globalThis.Request = class extends original {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, page) : input, init);
  }
};
const client = await import("./client");
globalThis.Request = original;
Reflect.deleteProperty(globalThis, "document");

export const { api, isLoginRequired } = client;
