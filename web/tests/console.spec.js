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
