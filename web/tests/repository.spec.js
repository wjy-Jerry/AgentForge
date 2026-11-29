import { expect, test } from "@playwright/test";

test("repository operator can submit, inspect a draft, and download after approval", async ({ page }) => {
  const token = "fixture-token";
  const id = "a".repeat(32);
  const base = "/api/v1/repository-runs";
  const diff = "diff --git a/src/core.py b/src/core.py\n";
  let run = null;
  await page.route("**/api/v1/runs", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/benchmark", (route) => route.fulfill({ json: null }));
  await page.route(/\/api\/v1\/repository-(profiles|runs)(?:\/|$)/, async (route) => {
    const request = route.request();
    expect(request.headers()["authorization"]).toBe(`Bearer ${token}`);
    const url = new URL(request.url());
    if (url.pathname === "/api/v1/repository-profiles") {
      return route.fulfill({ json: [{
        id: "date-format", issue: "Support an optional date format.", commit: "b".repeat(40), require_approval: true,
      }] });
    }
    if (url.pathname === base && request.method() === "POST") {
      expect(request.postDataJSON()).toEqual({
        profile: "date-format", engine: "auto", issue: "Keep default formatting unchanged.", routing_policy: "assisted",
      });
      run = { id, status: "paused", request: { task: "date-format", issue: "Keep default formatting unchanged.", engine: "auto" },
        result: { waiting_approval: true, completed: false } };
      return route.fulfill({ status: 202, json: { id } });
    }
    if (url.pathname === base) return route.fulfill({ json: run ? [run] : [] });
    if (url.pathname === `${base}/${id}`) return route.fulfill({ json: run });
    if (url.pathname.endsWith("/events")) {
      return route.fulfill({ json: url.searchParams.get("after") === "0" ? [
        { seq: 1, time: 0, kind: "repository_map", data: { files: 3 } },
      ] : [] });
    }
    if (url.pathname.endsWith("/preview")) return route.fulfill({ contentType: "text/plain", body: diff });
    if (url.pathname.endsWith("/approve")) {
      expect(request.postDataJSON()).toEqual({ approved: true });
      run = { ...run, status: "succeeded", result: { completed: true, artifact: "change.patch" } };
      return route.fulfill({ status: 202, json: { id } });
    }
    if (url.pathname.endsWith("/patch")) return route.fulfill({ contentType: "text/plain", body: diff });
    return route.fulfill({ status: 404 });
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "仓库级任务" });
  await panel.getByLabel("仓库操作令牌").fill(token);
  await panel.getByRole("button", { name: "连接仓库任务" }).click();
  await panel.getByLabel("任务需求", { exact: false }).fill("Keep default formatting unchanged.");
  await panel.getByLabel("模型辅助选路").check();
  await panel.getByRole("button", { name: "创建仓库运行" }).click();
  const detail = panel.getByRole("region", { name: "仓库运行详情" });
  await expect(detail.getByText("仓库地图")).toBeVisible();
  await expect(detail.getByRole("button", { name: "下载 Git Patch" })).toHaveCount(0);
  await detail.getByRole("button", { name: "查看待审批 Diff" }).click();
  await expect(detail.getByLabel("候选 Git Diff")).toContainText(diff.trim());
  await detail.getByRole("button", { name: "批准仓库补丁" }).click();
  const download = page.waitForEvent("download");
  await detail.getByRole("button", { name: "下载 Git Patch" }).click();
  expect((await download).suggestedFilename()).toBe("change.patch");
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});
