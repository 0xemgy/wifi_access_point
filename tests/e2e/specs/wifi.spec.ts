// Full workflow against simulated hardware. NOT a test of real WiFi hardware.
import { expect, test } from "@playwright/test";

import { applyChanges, login, nav, setFaults } from "./helpers";

test.describe.configure({ mode: "serial" });

test("login is required and wrong passwords are rejected", async ({ page }) => {
  await page.goto("/networks");
  await expect(page.getByText(/SIMULATION MODE/)).toBeVisible();
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill("wrong-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Invalid username or password.")).toBeVisible();
});

test("create a network, apply it and see clients", async ({ page }) => {
  await login(page);
  await nav(page, "WiFi Networks").click();
  await page.getByRole("button", { name: "New network" }).click();
  await page.getByLabel("Network name (SSID)").fill("E2E-Home");
  await page.getByLabel("WiFi password", { exact: true }).fill("e2e-secret-pass");
  await page.getByLabel("Network connection (bridge)").selectOption("eth1");
  await page.getByRole("button", { name: "Create" }).click();

  const card = page.getByRole("article", { name: "Network E2E-Home" });
  await expect(card.getByText("Not applied yet")).toBeVisible();
  await expect(page.getByText("Configuration saved, not applied")).toBeVisible();

  await applyChanges(page);
  await expect(page.getByText("Configuration applied", { exact: true })).toBeVisible();
  await expect(card.getByText("Broadcasting")).toBeVisible();
  await expect(page.getByText("WiFi active")).toBeVisible();

  await nav(page, "Connected Clients").click();
  await expect(page.getByRole("heading", { name: "Connected Clients" })).toBeVisible();
  await page.getByLabel("Network", { exact: true }).selectOption({ label: "E2E-Home" });
  await expect(page.getByRole("table")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("cell", { name: "E2E-Home" }).first()).toBeVisible();
});

test("hardware limits are enforced before applying", async ({ page }) => {
  await login(page);
  await nav(page, "WiFi Networks").click();
  // The limited simulated radio supports a single SSID: put two networks on it.
  for (const ssid of ["E2E-Limit-1", "E2E-Limit-2"]) {
    await page.getByRole("button", { name: "New network" }).click();
    await page.getByLabel("Network name (SSID)").fill(ssid);
    await page.getByLabel("WiFi password", { exact: true }).fill("e2e-secret-pass");
    await page.getByLabel("Radio").selectOption({ label: "Limited client card (simulated) (2.4 GHz)" });
    await page.getByRole("button", { name: "Create" }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
  }
  await expect(page.getByText("contains errors")).toBeVisible();
  await expect(page.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Review" }).click();
  await expect(page.getByText(/supports at most 1 SSID/)).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).first().click();

  await page.getByRole("button", { name: "Discard" }).click();
  await expect(page.getByRole("article", { name: "Network E2E-Limit-1" })).toBeHidden();
});

test("a failing apply is rolled back automatically", async ({ page }) => {
  await login(page);
  await nav(page, "WiFi Networks").click();
  const card = page.getByRole("article", { name: "Network E2E-Home" });
  await card.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Network name (SSID)").fill("E2E-Renamed");
  await page.getByRole("button", { name: "Save" }).click();

  await setFaults(page, { fail_apply_count: 1 });
  await applyChanges(page);
  await expect(page.getByText("Rollback performed")).toBeVisible();
  await expect(page.getByText(/previous configuration was restored/)).toBeVisible();

  // fault consumed: retry succeeds
  await applyChanges(page);
  await expect(page.getByText("Configuration applied", { exact: true })).toBeVisible();
  await expect(page.getByRole("article", { name: "Network E2E-Renamed" }).getByText("Broadcasting")).toBeVisible();
});

test("radio settings only offer supported options", async ({ page }) => {
  await login(page);
  await nav(page, "Radios").click();
  const limited = page.getByRole("form", { name: "Settings of Limited client card (simulated)" });
  await expect(limited.getByRole("option", { name: /5 GHz \(AP not permitted\)/ })).toBeDisabled();
  await expect(limited.getByLabel("Channel", { exact: true }).getByRole("option", { name: "Automatic" })).toHaveCount(0);

  const mediatek = page.getByRole("form", { name: "Settings of MediaTek MT7916 (simulated)" });
  await mediatek.getByLabel("Channel", { exact: true }).selectOption("36");
  await mediatek.getByLabel("Channel width").selectOption("80");
  await mediatek.getByRole("button", { name: "Save radio settings" }).click();
  await expect(page.getByText("Configuration saved, not applied")).toBeVisible();
  await applyChanges(page);
  await expect(page.getByText("Configuration applied", { exact: true })).toBeVisible();
  await expect(page.getByText("on channel 36")).toBeVisible();
});

test("backup can be downloaded", async ({ page }) => {
  await login(page);
  await nav(page, "System").click();
  await page.getByLabel("Password for the backup file").fill("backup-pass-1");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download backup" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^wap-backup-.*\.json$/);
  await expect(page.getByText("Backup downloaded.", { exact: false })).toBeVisible();
});

test("works on a phone @mobile", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: "Open menu" }).click();
  await nav(page, "WiFi Networks").click();
  await expect(page.getByRole("heading", { name: "WiFi Networks" })).toBeVisible();
  await expect(page.getByRole("article", { name: "Network E2E-Renamed" })).toBeVisible();
  await page.getByRole("button", { name: "Open menu" }).click();
  await nav(page, "Connected Clients").click();
  await expect(page.getByRole("heading", { name: "Connected Clients" })).toBeVisible();
});
