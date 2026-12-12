import { describe, expect, test } from "bun:test";
import { isNewerRelease, isReleaseTag } from "./version";

describe("isReleaseTag", () => {
  test("accepts the tags of yubal-sec", () => {
    for (const tag of [
      "v0.11.0-sec",
      "v0.11.0-sec.1",
      "v1.20.3-sec.12",
      "0.11.0-sec",
    ]) {
      expect(isReleaseTag(tag)).toBe(true);
    }
  });

  test("rejects other tags", () => {
    for (const tag of [
      "ext-v0.1.0",
      "v0.11.0",
      "v0.11.0-sec-3-gabc1234",
      "v0.11.0-sec.",
      "v0.11.0-rc.1",
      "v0.11-sec",
      "dev",
      "",
    ]) {
      expect(isReleaseTag(tag)).toBe(false);
    }
  });
});

describe("isNewerRelease", () => {
  test("compares the version of yubal first", () => {
    expect(isNewerRelease("v0.11.0-sec", "v0.12.0-sec")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec", "v0.11.1-sec")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec", "v1.0.0-sec")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec.3", "v0.12.0-sec")).toBe(true);
    expect(isNewerRelease("v0.12.0-sec", "v0.11.0-sec.3")).toBe(false);
  });

  test("compares numbers, not text", () => {
    expect(isNewerRelease("v0.9.0-sec", "v0.10.0-sec")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec.9", "v0.11.0-sec.10")).toBe(true);
  });

  test("then the releases of yubal-sec alone", () => {
    expect(isNewerRelease("v0.11.0-sec", "v0.11.0-sec.1")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec.1", "v0.11.0-sec.2")).toBe(true);
    expect(isNewerRelease("v0.11.0-sec.1", "v0.11.0-sec")).toBe(false);
  });

  test("is false for the same release", () => {
    expect(isNewerRelease("v0.11.0-sec", "v0.11.0-sec")).toBe(false);
    expect(isNewerRelease("v0.11.0-sec.2", "v0.11.0-sec.2")).toBe(false);
  });

  test("is false when either tag is not a release", () => {
    expect(isNewerRelease("v0.11.0-sec", "ext-v0.2.0")).toBe(false);
    expect(isNewerRelease("dev", "v0.12.0-sec")).toBe(false);
    expect(isNewerRelease("v0.11.0-sec-3-gabc1234", "v0.12.0-sec")).toBe(false);
  });
});
