import { test, expect } from "@playwright/test";
import { tmpdir } from "node:os";
import { join } from "node:path";
test("isolated API, OCR, evidence, local model and tenant boundaries", async ({
  page: p,
  request,
}) => {
  const password = process.env.ATLAS_TEST_PASSWORD!;
  const name = process.env.ATLAS_TEST_USER!;
  const button = (label: string) =>
    p.getByRole("button", { name: label, exact: true });
  const shot = async (screen: string) => {
    for (const width of [360, 768, 1440]) {
      await p.setViewportSize({ width, height: width === 360 ? 800 : 900 });
      expect(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBeTruthy();
      if (screen !== "login") {
        const active = p.locator('nav button[aria-current="page"]');
        await expect(active).toHaveText(
          screen === "settings"
            ? "Settings"
            : screen === "documents"
              ? "Documents"
              : "Workspace",
        );
        await expect(active).toHaveCSS("background-color", "rgb(22, 52, 57)");
        expect(
          await p
            .locator("button:visible")
            .evaluateAll((nodes) =>
              nodes.every((n) => n.clientHeight >= 42 && n.clientWidth >= 42),
            ),
        ).toBeTruthy();
      }
      await p.screenshot({
        path: join(tmpdir(), "atlas07", screen + "-" + width + ".png"),
        fullPage: true,
      });
    }
  };
  const login = async (user: string) => {
    await p.getByLabel("Username").fill(user);
    await p.getByLabel("Password").fill(password);
    await button("Sign in").click();
    await expect(button("Workspace")).toBeVisible();
  };
  const ask = async (q: string) => {
    await p.getByLabel("Question", { exact: true }).fill(q);
    const response = p.waitForResponse((r) => r.url().endsWith("/query"));
    await p.getByLabel("Question", { exact: true }).press("Enter");
    const result = await response;
    expect(result.status()).toEqual(200);
    return result.json();
  };
  await p.goto("/workspace/");
  await shot("login");
  await login(name);
  await shot("workspace");
  await button("Documents").first().click();
  const csv = {
    name: "Solar.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("unit,voltage,weight\nSolar,18 V,4 kg"),
  };
  for (const file of [
    join(process.env.ATLAS_FIXTURES!, "atlas07-native.pdf"),
    join(process.env.ATLAS_FIXTURES!, "atlas07-scan.pdf"),
    csv,
    csv,
  ]) {
    const response = p.waitForResponse((r) => r.url().endsWith("/upload-doc"));
    await p.locator("input[type=file]").setInputFiles(file);
    const result = await response;
    expect(result.status()).toEqual(201);
    const data = await result.json();
    await expect(p.getByRole("status")).toContainText(
      data.duplicate ? "Already indexed" : "Upload complete",
    );
  }
  await expect(p.getByRole("status")).toContainText("Already indexed");
  await expect(p.locator(".record")).toHaveCount(3);
  await p.getByText("Solar.csv", { exact: true }).click();
  await expect(p.getByRole("status")).toContainText("1 page · 1 chunk");
  await shot("documents");
  await p.locator(".record details details summary:visible").first().click();
  const id = await p.locator(".record code:visible").innerText();
  await button("Workspace").click();
  const q = "What is Solar voltage?";
  const a = await ask(q);
  expect(a.answer).toContain("18 V");
  await p.locator(".source summary").first().click();
  await expect(p.locator("blockquote").first()).toContainText("18 V");
  await p.locator("article details").last().locator("summary").click();
  await expect(p.getByText("LLM not required")).toBeVisible();
  await shot("evidence");
  expect((await ask(q)).cache_hit).toBe(true);
  expect((await ask("What is Neptune population?")).answer_status).toBe(
    "insufficient",
  );
  await expect(
    p.getByText("Insufficient evidence", { exact: true }).first(),
  ).toBeVisible();
  await button("General").click();
  const g = await ask("Name one planet.");
  expect(g.answer_status).toBe("general");
  expect(g.execution.provider).toBe("ollama");
  await button("Settings").click();
  await shot("settings");
  await button("Sign out").click();
  await expect(p.locator("article")).toHaveCount(0);
  expect(
    await p.evaluate(() => localStorage.length + sessionStorage.length),
  ).toBe(0);
  await login(name + "b");
  expect((await ask(q)).answer).toBeFalsy();
  await button("Documents").first().click();
  await expect(p.getByText(/No documents/)).toBeVisible();
  for (const [suffix, status] of [
    ["b", 404],
    ["v", 403],
    ["e", 403],
  ] as const) {
    const auth = await request.post("/auth/login", {
      data: { user_id: name + suffix, password },
    });
    const headers = {
      Authorization: "Bearer " + (await auth.json()).access_token,
    };
    expect(
      (
        await request.delete("/documents?document_id=" + id, { headers })
      ).status(),
    ).toBe(status);
    if (suffix !== "b")
      expect(
        (
          await request.post("/upload-doc", {
            headers,
            multipart: { file: csv, file_type: "csv" },
          })
        ).status(),
      ).toBe(suffix === "e" ? 201 : 403);
    await request.post("/auth/logout", { headers });
  }
  await button("Sign out").click();
  await login(name + "v");
  await button("Documents").first().click();
  await expect(p.locator(".record")).toHaveCount(3);
  await expect(p.locator(".drop")).toHaveCount(0);
  await button("Sign out").click();
  await login(name);
  await button("Documents").first().click();
  p.once("dialog", (d) => d.accept());
  await button("Delete Solar.csv").click();
  await expect(p.getByRole("status")).toContainText("deleted");
  await button("Workspace").click();
  expect((await ask(q)).answer).toBeFalsy();
  await button("Sign out").click();
});
