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

test("repository memory opt-in, provenance, comparison and mutation stay operator scoped", async ({ page }) => {
  const token = "fixture-memory-token";
  const id = "1".repeat(32);
  const memoryId = "2".repeat(32);
  const base = "/api/v1/repository-runs";
  const memory = "/api/v1/repository-profiles/date-format/memory";
  const record = {
    id: memoryId, kind: "semantic", topic: "date-formatting", content: "Use the public date formatter.",
    source_task: "bootstrap-date", source_run: "verified-source", commit: "b".repeat(40), version: 1,
    verification: "verified", active: true, evidence: ["original-suite:passed"],
  };
  let present = true;
  let run;
  await page.route("**/api/v1/runs", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/benchmark", (route) => route.fulfill({ json: null }));
  await page.route(/\/api\/v1\/repository-(profiles|runs|memory-results)(?:\/|\?|$)/, async (route) => {
    const request = route.request();
    expect(request.headers()["authorization"]).toBe(`Bearer ${token}`);
    const url = new URL(request.url());
    if (url.pathname === "/api/v1/repository-profiles") {
      return route.fulfill({ json: [
        { id: "date-format", issue: "Default task.", commit: "b".repeat(40), require_approval: true, memory_available: true },
        { id: "no-memory", issue: "Other project.", commit: "c".repeat(40), require_approval: true },
      ] });
    }
    if (url.pathname === base && request.method() === "POST") {
      expect(request.postDataJSON().memory_enabled).toBe(true);
      run = { id, status: "running", result: null,
        request: { task: "date-format", issue: null, engine: "auto", memory_enabled: true } };
      return route.fulfill({ status: 202, json: { id } });
    }
    if (url.pathname === base) return route.fulfill({ json: run ? [run] : [] });
    if (url.pathname === `${base}/${id}`) return route.fulfill({ json: run });
    if (url.pathname === `${base}/${id}/events`) {
      return route.fulfill({ json: url.searchParams.get("after") === "0" ? [
        { seq: 1, time: 0, kind: "memory_injected", data: { injected_units: 12 } },
      ] : [] });
    }
    if (url.pathname === memory) {
      const includeInactive = url.searchParams.get("include_inactive") === "true";
      const requestedKind = url.searchParams.get("kind");
      return route.fulfill({ json: present && (record.active || includeInactive) &&
        (!requestedKind || record.kind === requestedKind) ? [record] : [] });
    }
    if (url.pathname === `${memory}/${memoryId}/invalidate` && request.method() === "POST") {
      record.active = false;
      return route.fulfill({ status: 204 });
    }
    if (url.pathname === `${memory}/${memoryId}` && request.method() === "DELETE") {
      present = false;
      return route.fulfill({ status: 204 });
    }
    if (url.pathname === "/api/v1/repository-memory-results") {
      return route.fulfill({ json: [{
        arm: "memory_off", mode: "model", split: "holdout", passed: 1, attempts: 2,
        model_calls: 3, input_tokens: null, output_tokens: 12, wall_median_ms: 301,
      }] });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "仓库级任务" });
  await panel.getByLabel("仓库操作令牌").fill(token);
  await panel.getByRole("button", { name: "连接仓库任务" }).click();
  const toggle = panel.getByLabel("本次运行启用长期记忆");
  await expect(toggle).not.toBeChecked();
  await toggle.check();
  await panel.getByLabel("仓库任务配置").selectOption("no-memory");
  await expect(toggle).toHaveCount(0);
  await panel.getByLabel("仓库任务配置").selectOption("date-format");
  await expect(toggle).not.toBeChecked();
  await toggle.check();
  await panel.getByRole("button", { name: "创建仓库运行" }).click();
  await expect(panel.getByText("记忆注入与预算")).toBeVisible();
  await panel.getByText("长期记忆 · date-format").click();
  const item = panel.getByText(/^date-formatting/);
  await item.click();
  await expect(panel.getByText("verified-source")).toBeVisible();
  await panel.getByLabel("记忆类型").selectOption("episodic");
  await expect(panel.getByText("当前筛选没有记忆。")).toBeVisible();
  await panel.getByLabel("记忆类型").selectOption("semantic");
  await item.click();
  await panel.getByRole("button", { name: "使这条记忆失效" }).click();
  await expect(panel.getByText("当前筛选没有记忆。")).toBeVisible();
  await panel.getByLabel("显示已失效的记忆").check();
  await item.click();
  await panel.getByRole("button", { name: "删除这条记忆", exact: true }).click();
  await expect(item).toBeVisible();
  await panel.getByRole("button", { name: "确认删除这条记忆" }).click();
  await expect(item).toHaveCount(0);
  await panel.getByText("记忆评测对照").click();
  await expect(panel.getByRole("cell", { name: "关闭记忆" })).toBeVisible();
  await expect(panel.getByRole("cell", { name: "缺失" })).toBeVisible();
});
