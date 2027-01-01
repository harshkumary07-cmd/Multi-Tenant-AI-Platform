import { rate, compatible } from "../src/Analytics";
import { countLabel } from "../src/Library";
import { expect, it, vi, afterEach } from "vitest";
import { fileType, request } from "../src/api";
afterEach(() => {
  vi.unstubAllGlobals();
});
it.each([
  ["a.JPG", "jpeg"],
  ["x.PNG", "png"],
  ["a.pdf.exe", null],
  ["notes.csv", "csv"],
  ["x.PDF", "pdf"],
])("checks %s", (name, type) => {
  expect(fileType({ name, size: 1 }, 1)).toBe(type);
  expect(fileType({ name, size: 0 }, 1)).toBeNull();
  expect(fileType({ name, size: 1048577 }, 1)).toBeNull();
});
it("does not forward server error details or bearer credentials in URLs", async () => {
  const fetcher = vi.fn(async () => new Response("sensitive", { status: 403 }));
  vi.stubGlobal("fetch", fetcher);
  await expect(request("/documents", "synthetic")).rejects.toThrow(
    /^Access denied by workspace policy\.$/,
  );
  expect(fetcher).toHaveBeenCalledWith(
    "/documents",
    expect.objectContaining({
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      headers: { Authorization: "Bearer synthetic" },
    }),
  );
});

it("distinguishes singular and plural counts", () => {
  expect(countLabel(1, "page")).toBe("1 page");
  expect(countLabel(1, "chunk")).toBe("1 chunk");
  expect(countLabel(2, "page")).toBe("2 pages");
  expect(countLabel(12, "chunk")).toBe("12 chunks");
});

it("retains unknown denominators and rejects incompatible evaluations", () => {
  expect(rate(1, 3)).toBe("33.33%");
  expect(rate(0, 0)).toBe("No sample");
  const r = {
    task: "model",
    profile: "fixture",
    split: "dev",
    run: "x",
    revision: "a",
    implementation: "a",
    environment: "test",
    timestamp: 1,
    fingerprint: "x",
    version: 1,
    dataset: "x",
    n: 3,
    configuration: "test",
    components: "test",
    settings: {},
    metrics: {},
  };
  expect(compatible(r, { ...r, profile: "another" })).toBeTruthy();
  for (const change of [
    { split: "final" },
    { implementation: "b" },
    { fingerprint: "z" },
    { task: "answer" },
    { n: 4 },
  ])
    expect(compatible(r, { ...r, ...change })).toBeFalsy();
});
