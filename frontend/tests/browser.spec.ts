import { test, expect, type Page } from "@playwright/test";
async function signIn(p: Page, ttl = 3600, role = "viewer") {
  await p.route("**/auth/login", (r) =>
    r.fulfill({ json: { access_token: "synthetic", expires_in: ttl } }),
  );
  await p.route("**/auth/me", (r) =>
    r.fulfill({
      json: {
        role,
        tenant_id: "sandbox",
        user_id: "demo",
        general_enabled: true,
      },
    }),
  );
  await p.goto("/workspace/");
  await expect(p.getByLabel("Question", { exact: true })).toHaveCount(0);
  await p.keyboard.press("Tab");
  await expect(p.getByLabel("Username")).toBeFocused();
  await p.getByLabel("Username").fill("demo");
  await p.getByLabel("Password").fill("synthetic");
  await p.getByRole("button", { name: "Sign in" }).click();
  await expect(p.getByLabel("Question", { exact: true })).toBeVisible();
}
test("expiration removes private drafts", async ({ page: p }) => {
  await p.clock.install();
  await signIn(p, 60);
  await p.locator("textarea").fill("private draft");
  await p.clock.fastForward(61000);
  await expect(p.getByLabel("Username")).toBeVisible();
  await expect(p.locator("textarea")).toHaveCount(0);
});
test("failure recovery, status, inert citations and revocation", async ({
  page: p,
}) => {
  await signIn(p);
  const q = p.locator("textarea");
  await q.fill("private question");
  for (const [code, message] of [
    [403, "Access denied"],
    [422, "Check your input"],
    [429, "Request limit"],
    [503, "Service unavailable"],
    [0, "Connection interrupted"],
  ] as const) {
    await p.route(
      "**/query",
      (r) =>
        code ? r.fulfill({ status: code, body: "sensitive" }) : r.abort(),
      { times: 1 },
    );
    await q.press("Enter");
    await expect(p.getByRole("alert")).toContainText(message);
    await expect(p.locator("body")).not.toContainText("sensitive");
  }
  const attack = "<img src=x onerror=alert(1)> [open](javascript:alert(1))";
  for (const [answer_status, label] of Object.entries({
    ambiguous: "Ambiguous",
    partial: "Partial",
    conflicting: "Conflicting evidence",
    unverified: "Unverified",
    general: "General knowledge · Unverified",
    answered: "Answered",
  })) {
    await p.route(
      "**/query",
      (r) => {
        expect(r.request().postDataJSON()).toEqual({
          query: "private question",
          mode: "document",
          local_only: true,
        });
        return r.fulfill({
          json: {
            answer_status,
            query: "private question",
            answer: attack,
            missing_information: [],
            citations: [{ source: attack, quote: attack, warnings: [] }],
            execution: {
              path: "extract",
              usage_source: "none",
              estimated_usd: null,
            },
          },
        });
      },
      { times: 1 },
    );
    await q.fill("private question");
    await q.press("Enter");
    await expect(p.locator(".status").first()).toHaveText(label);
  }
  await p.locator(".source summary").first().click();
  await expect(p.locator("blockquote").first()).toHaveText(attack);
  await expect(p.locator("article img,article a")).toHaveCount(0);
  await p
    .getByText(/Deterministic extraction/)
    .first()
    .click();
  await expect(p.getByText(/Estimated cost: Unknown/).first()).toBeVisible();
  await p.route("**/query", (r) => r.fulfill({ status: 401 }));
  await q.fill("private question");
  await q.press("Enter");
  await expect(p.getByLabel("Username")).toBeVisible();
  await expect(p.locator("body")).not.toContainText("private question");
});

test("late answers cannot return after logout and reauthentication", async ({
  page: p,
}) => {
  await signIn(p);
  await expect(p.getByText("Analytics")).toHaveCount(0);
  const attack = "<img src=x onerror=alert(1)>.pdf";
  await p.route("**/documents?*", (r) =>
    r.fulfill({
      json: [{ filename: attack, document_id: "doc_x", warnings: [] }],
    }),
  );
  await p.locator("nav").getByText("Documents").click();
  await expect(p.locator(".record")).toContainText(attack);
  await expect(p.locator(".record img")).toHaveCount(0);
  await p.locator("nav").getByText("Workspace").click();
  await p.route("**/auth/logout", (r) => r.fulfill({ status: 204 }));
  let release!: () => void;
  const pending = new Promise<void>((resolve) => (release = resolve));
  await p.route("**/query", async (r) => {
    await pending;
    await r.fulfill({
      json: {
        query: "secret question",
        answer: "late answer",
        answer_status: "answered",
        citations: [],
        sources: [],
        missing_information: [],
      },
    });
  });
  await p.locator("textarea").fill("secret question");
  const sent = p.waitForRequest("**/query");
  await p.locator("textarea").press("Enter");
  await sent;
  await p.getByText("Sign out").click();
  await p.getByLabel("Username").fill("other");
  await p.getByLabel("Password").fill("synthetic");
  await p.getByRole("button", { name: "Sign in" }).click();
  await expect(p.locator("textarea")).toBeVisible();
  const received = p.waitForResponse("**/query");
  release();
  await (await received).finished();
  await p.locator("nav").getByText("Settings").click();
  await p.locator("nav").getByText("Workspace").click();
  await expect(p.locator("article")).toHaveCount(0);
  await expect(p.locator("textarea")).toHaveValue("");
});

test("owner filters, archive compatibility, outage and late analytics", async ({
  page: p,
}) => {
  await signIn(p, 3600, "owner");
  let release!: () => void;
  const pending = new Promise<void>((resolve) => (release = resolve));
  const sample = {
    incomplete: true,
    retention_limited: true,
    drops_since_start: 0,
    workload: "synthetic",
    requests: 2,
    seconds: 3600,
    as_of: 3600,
    latest: 200,
    volume: Array(12).fill(0),
    cache_n: 0,
    hit_rate: null,
    counts: { operation: { query: 2 }, model: { "<script>bad()</script>": 1 } },
    totals: {},
    latency: { query_ms: { n: 2, p95: 89 } },
  };
  await p.route("**/analytics?hours=*", async (r) => {
    const hours = new URL(r.request().url()).searchParams.get("hours");
    if (hours === "720") {
      await pending;
      await r.fulfill({ json: sample });
      return;
    }
    if (hours === "168") {
      await r.fulfill({ status: 503 });
      return;
    }
    await r.fulfill({
      json: hours === "1" ? sample : { ...sample, requests: 0 },
    });
  });
  const run = {
    run: "a",
    task: "retrieval",
    split: "final",
    profile: "legacy",
    n: 10,
    metrics: { recall: 0.25 },
  };
  await p.route("**/analytics/evaluations", (r) =>
    r.fulfill({
      json: {
        definitions: { recall: "Fraction" },
        runs: [
          run,
          { ...run, run: "b", profile: "hybrid" },
          { ...run, run: "c", split: "dev" },
        ],
      },
    }),
  );
  await p.locator("nav").getByText("Analytics").click();
  await expect(p.getByText(/No operations/)).toBeVisible();
  const window = p.getByLabel("Time range");
  await window.selectOption("1");
  await expect(p.getByRole("alert")).toContainText("Retention");
  await expect(p.getByRole("columnheader", { name: "Samples" })).toBeVisible();
  await expect(p.getByText("89 ms", { exact: true })).toBeVisible();
  await expect(p.getByText("n=2", { exact: true })).toBeVisible();
  await p.getByText("Models", { exact: true }).click();
  await expect(p.getByText(/Estimated spend Unknown/)).toBeVisible();
  await expect(p.locator(".analytics script")).toHaveCount(0);
  await window.selectOption("168");
  await expect(p.getByRole("alert")).toBeVisible();
  await p.getByText("Evaluations", { exact: true }).click();
  await p.getByLabel("Run", { exact: true }).selectOption("b");
  await p.getByLabel("Compare with").selectOption("a");
  await expect(p.getByText(/Left hybrid/)).toBeVisible();
  await p.getByLabel("Compare with").selectOption("c");
  await expect(p.getByRole("alert")).toContainText("Incompatible");
  await p.getByLabel("Task", { exact: true }).selectOption("model");
  await expect(p.getByText(/python -m scripts.evaluate_atlas/)).toBeVisible();
  await p.getByText("Overview", { exact: true }).click();
  await expect(p.getByRole("alert")).toBeVisible();
  const sent = p.waitForRequest("**/analytics?hours=720");
  await window.selectOption("720");
  await sent;
  await expect(p.getByRole("status")).toBeVisible();
  await p.route("**/auth/logout", (r) => r.fulfill({ status: 204 }));
  await p.getByText("Sign out").click();
  await expect(p.getByLabel("Username")).toBeVisible();
  const received = p.waitForResponse("**/analytics?hours=720");
  release();
  await (await received).finished();
  await expect(p.locator(".analytics")).toHaveCount(0);
});
