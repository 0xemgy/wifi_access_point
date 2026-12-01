import { expect, type Page } from "@playwright/test";

export async function login(page: Page, password = "admin") {
  await page.goto("/");
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

export function nav(page: Page, name: string) {
  return page.getByRole("navigation", { name: "Main" }).getByRole("link", { name });
}

/** Mock-only fault injection through the API, using the page's session. */
export async function setFaults(page: Page, faults: Record<string, unknown>) {
  const session = await (await page.request.get("/api/v1/auth/session")).json();
  const res = await page.request.put("/api/v1/mock/faults", {
    data: faults,
    headers: { "X-CSRF-Token": session.csrf_token },
  });
  expect(res.ok()).toBeTruthy();
}

export async function applyChanges(page: Page) {
  await page.getByRole("button", { name: "Apply", exact: true }).click();
}
