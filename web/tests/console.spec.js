import { expect, test } from "@playwright/test";

test("run a repair fixture, inspect the pause and download after approval", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Agent Harness" })).toBeVisible();
  await page.getByLabel("执行引擎").selectOption("adaptive");
  await page.getByLabel("注入可复现缺陷").check();
  await page.getByLabel("修复后审批").check();
  await page.getByRole("button", { name: "开始运行" }).click();
  const detail = page.getByRole("region", { name: "运行详情" });
  await expect(detail.getByText("等待审批", { exact: true })).toBeVisible();
  await expect(detail.getByText("任务计划", { exact: true })).toBeVisible();
  await expect(detail.getByText("修复验收", { exact: true })).toBeVisible();
  await expect(detail.getByRole("link", { name: "下载验收通过的 ZIP" })).toHaveCount(0);
  await detail.getByRole("button", { name: "批准修复" }).click();
  const artifact = detail.getByRole("link", { name: "下载验收通过的 ZIP" });
  await expect(artifact).toBeVisible();
  const result = await page.request.get(await artifact.getAttribute("href"));
  expect(result.ok()).toBeTruthy();
  expect((await result.body()).subarray(0, 2).toString()).toBe("PK");
});

test("expanded benchmark separates generation and controlled repair", async ({ page }) => {
  const metrics = { attempts: 1, completed: 1, external_tests_passed: 2, external_tests_expected: 2,
    median_ms: 1200, p95_ms: 1200, input_tokens: null, output_tokens: null, estimated_cost_usd: null };
  await page.route("**/api/v1/benchmark", (route) => route.fulfill({
    json: { manifest: { mode: "fixture", repeats: 1 }, summary: {
      generation: { all: { original: metrics } }, controlled: { all: { adaptive: metrics } },
    } },
  }));
  await page.goto("/");
  const panel = page.getByRole("region", { name: "引擎评测" });
  await expect(panel.getByRole("row").filter({ hasText: "规格生成" })).toContainText("原始线性流程");
  await expect(panel.getByRole("row").filter({ hasText: "脚本化修复" })).toContainText("自适应 Agent");
});
