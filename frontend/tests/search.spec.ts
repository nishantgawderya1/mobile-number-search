import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("filters, sorts and paginates live inventory", async ({ page }) => {
  await page.goto("/");
  const table = page.getByRole("table", { name: "Matching mobile numbers" });
  await expect(table.locator("tbody tr")).toHaveCount(8);

  await page.getByRole("textbox", { name: "Pattern 1", exact: true }).fill("XX9");
  await page.getByRole("button", { name: "Search numbers" }).click();
  await expect(page.getByRole("alert")).toContainText("Enter 10 to 12 characters");
  await expect(page.getByRole("textbox", { name: "Pattern 1", exact: true })).toBeFocused();

  await page.getByRole("button", { name: "98765XXXXX", exact: true }).click();
  await page.getByRole("button", { name: "Add pattern" }).click();
  await page.getByRole("textbox", { name: "Pattern 2", exact: true }).fill("x9x9x9x9x9x");
  await page.getByRole("textbox", { name: "From", exact: true }).fill("9876500004");
  await page.getByRole("button", { name: "Search numbers" }).click();

  await expect(table.getByRole("button", { name: "Hold 9876500004" })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("17 results found");
  await expect(table.getByRole("button", { name: "Hold 9876500003" })).toHaveCount(0);
  await expect(table.locator("mark").first()).toBeVisible();

  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("navigation", { name: "Search result pages" })).toContainText("Page 2");
  await expect(table.getByRole("button", { name: "Hold 9876500012" })).toBeVisible();
  await expect(page.getByRole("status")).toContainText("17 results found");
  await page.getByRole("button", { name: "Previous" }).click();
  await expect(table.getByRole("button", { name: "Hold 9876500004" })).toBeVisible();

  await page.getByLabel("Sort results").selectOption("number_desc");
  await expect(table.locator("tbody tr").first().getByRole("button")).toHaveAccessibleName("Hold 129876500020");
  await expect(table.getByRole("button", { name: "Hold 19999999999" })).toBeVisible();

  await page.getByLabel("Match scope").selectOption("full");
  await page.getByRole("button", { name: "Search numbers" }).click();
  await expect(table.locator("tbody tr").first().getByRole("button")).toHaveAccessibleName("Hold 19999999999");
  await expect(table.getByRole("button", { name: "Hold 129876500020" })).toHaveCount(0);

  await page.getByLabel("Availability", { exact: true }).selectOption("unavailable");
  await page.getByRole("button", { name: "Search numbers" }).click();
  await expect(table.getByRole("row").last()).toContainText("9876500019");
  await expect(page.getByRole("status")).toContainText("1 result found");
  await expect(table.getByRole("button")).toHaveCount(0);

  await page.getByRole("textbox", { name: "Pattern 1", exact: true }).fill("0000000000");
  await page.getByRole("button", { name: "Remove pattern 2" }).click();
  await page.getByRole("button", { name: "Search numbers" }).click();
  await expect(page.getByRole("heading", { name: "No matching numbers" })).toBeVisible();
  await expect(page.getByRole("status")).toContainText(/0 results found · Returned in (?:<1|\d+) ms/);
});

test("reports the request duration and explains the patterns that matched each number", async ({ page }) => {
  await page.goto("/");
  const resultsStatus = page.getByRole("status");
  const table = page.getByRole("table", { name: "Matching mobile numbers" });
  await expect(resultsStatus).toContainText(/21 results found · Returned in (?:<1|\d+) ms/);
  await expect(table.locator("summary")).toHaveCount(0);

  await page.route("**/search", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 120));
    await route.continue();
  }, { times: 1 });
  await page.getByRole("textbox", { name: "Pattern 1", exact: true }).fill("98765XXXXX");
  await page.getByRole("button", { name: "Add pattern" }).click();
  await page.getByRole("textbox", { name: "Pattern 2", exact: true }).fill("XXXXX00004");
  await page.getByRole("button", { name: "Add pattern" }).click();
  await page.getByRole("textbox", { name: "Pattern 3", exact: true }).fill("X9X9X9X9X9X");
  await page.getByRole("button", { name: "Search numbers" }).click();

  const row = table.getByRole("row").filter({ has: page.getByRole("button", { name: "Hold 9876500004", exact: true }) });
  const summary = row.locator("summary");
  const matches = row.getByRole("listitem");
  await expect(summary).toBeVisible();
  expect(Number((await resultsStatus.textContent())?.match(/Returned in (\d+) ms/)?.[1])).toBeGreaterThanOrEqual(110);
  await expect(matches).toHaveCount(0);
  await summary.focus();
  await summary.press("Enter");
  await expect(matches).toHaveText(["98765XXXXX", "XXXXX00004"]);
  await page.setViewportSize({ width: 320, height: 760 });
  await expect(matches.first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);

  await page.getByRole("button", { name: "Remove pattern 3" }).click();
  await page.getByRole("button", { name: "Remove pattern 2" }).click();
  await page.getByRole("button", { name: "Search numbers" }).click();
  await expect(table.getByRole("button", { name: "Hold 9876500004", exact: true })).toBeVisible();
  await expect(table.locator("summary")).toHaveCount(0);
});

test("two browser sessions contend for one hold and the winner sees the countdown", async ({ browser, baseURL }) => {
  const contexts = await Promise.all([
    browser.newContext({ baseURL, permissions: ["clipboard-read", "clipboard-write"] }),
    browser.newContext({ baseURL, permissions: ["clipboard-read", "clipboard-write"] }),
  ]);
  try {
    const pages = await Promise.all(contexts.map((context) => context.newPage()));
    const target = "0012300000";
    await Promise.all(pages.map(async (page) => {
      await page.clock.install();
      await page.goto("/");
      await page.getByRole("textbox", { name: "Pattern 1", exact: true }).fill(target);
      await page.getByRole("button", { name: "Search numbers" }).click();
      await expect(page.getByRole("button", { name: `Hold ${target}` })).toBeVisible();
    }));

    const responses = await Promise.all(pages.map(async (page) => {
      const response = page.waitForResponse((reply) => reply.url().endsWith("/hold"));
      await page.getByRole("button", { name: `Hold ${target}` }).click();
      return response;
    }));
    expect(responses.map((response) => response.status()).sort()).toEqual([200, 409]);

    const winnerIndex = responses.findIndex((response) => response.ok());
    const winner = pages[winnerIndex];
    const loser = pages[1 - winnerIndex];
    const hold = await responses[winnerIndex].json();
    expect(Date.parse(hold.expires_at) - Date.now()).toBeGreaterThan(295_000);
    expect(Date.parse(hold.expires_at) - Date.now()).toBeLessThanOrEqual(300_000);
    const timer = winner.getByRole("timer", { name: `Time remaining for ${target}` });
    await expect(timer).toHaveText(/^(5:00|4:5[5-9])$/);
    await winner.bringToFront();
    await winner.getByRole("button", { name: `Copy ${target}` }).click();
    await expect(winner.getByText("Number copied.")).toBeVisible();
    expect(await winner.evaluate(() => navigator.clipboard.readText())).toBe(target);
    await expect(loser.getByRole("alert")).toContainText("is no longer available");
    for (const page of pages) {
      await expect(page.getByRole("heading", { name: "No matching numbers" })).toBeVisible();
      await expect(page.getByText(/0 results found/)).toBeVisible();
    }

    await winner.reload();
    await expect(timer).toBeVisible();
    const before = await timer.textContent();
    await winner.clock.fastForward(3_000);
    await expect(timer).not.toHaveText(before!);
    await winner.clock.fastForward(300_000);
    await expect(winner.getByText("No active holds.")).toBeVisible();
  } finally {
    await Promise.all(contexts.map((context) => context.close()));
  }
});

test("a lost hold response can be retried without extending the reservation", async ({ page }) => {
  const target = "9876500018";
  let firstKey = "";
  let firstExpiry = "";
  await page.route("**/numbers/*/hold", async (route) => {
    if (firstKey) {
      const reply = await route.fetch();
      expect(route.request().headers()["idempotency-key"]).toBe(firstKey);
      expect((await reply.json()).expires_at).toBe(firstExpiry);
      await route.fulfill({ response: reply });
      return;
    }
    firstKey = route.request().headers()["idempotency-key"];
    const reply = await route.fetch();
    expect(reply.ok()).toBeTruthy();
    firstExpiry = (await reply.json()).expires_at;
    await route.abort();
  });
  await page.goto("/");
  await page.getByRole("textbox", { name: "Pattern 1", exact: true }).fill(target);
  await page.getByRole("button", { name: "Search numbers" }).click();
  const hold = page.getByRole("button", { name: `Hold ${target}` });
  await hold.click();
  await expect(page.getByRole("alert")).toContainText("We couldn’t confirm the hold");
  await hold.click();
  await expect(page.getByRole("timer", { name: `Time remaining for ${target}` })).toBeVisible();
  await expect(page.getByRole("heading", { name: "No matching numbers" })).toBeVisible();
});

test("mobile layout stays within its viewport and passes an automated accessibility scan", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("table")).toBeVisible();
  await expect(page.getByLabel("Match scope")).toBeHidden();
  await page.getByRole("button", { name: "More filters" }).click();
  await expect(page.getByLabel("Match scope")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const audit = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(audit.violations).toEqual([]);
});
