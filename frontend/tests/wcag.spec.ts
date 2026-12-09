import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test.describe("WCAG 2.2 AA Accessibility & Layout @wcag", () => {
  test("skip link, keyboard navigation, language toggle, dark theme, and 0 axe violations @wcag", async ({
    page
  }) => {
    await page.goto("/");

    // 2.4.1 Bypass Blocks: first Tab hits skip link
    await page.keyboard.press("Tab");
    const skipLink = page.locator("a.skip-link");
    await expect(skipLink).toBeFocused();

    // 3.1.1 Language of Page: en -> hi -> en
    await expect(page.locator("html")).toHaveAttribute("lang", "en");
    await page.getByRole("button", { name: /Switch language/i }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "hi");
    await page.getByRole("button", { name: /Switch language/i }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    // 2.5.8 Target Size (>= 24x24px)
    const buttons = page.locator("button, a.skip-link");
    const count = await buttons.count();
    for (let i = 0; i < count; i += 1) {
      const box = await buttons.nth(i).boundingBox();
      if (box && box.width > 0 && box.height > 0) {
        expect(box.width).toBeGreaterThanOrEqual(24);
        expect(box.height).toBeGreaterThanOrEqual(24);
      }
    }

    // Light theme axe-core check
    const lightResults = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(lightResults.violations).toEqual([]);

    // Dark theme axe-core check
    await page.getByRole("button", { name: /Dark Theme/i }).click();
    const darkResults = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(darkResults.violations).toEqual([]);

    // 3.2.6 Consistent Help modal + Escape dismissal (2.1.2)
    await page.getByRole("button", { name: /Help & SOP Guide/i }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("320px viewport reflow has zero horizontal overflow @wcag", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto("/");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
    expect(overflow).toBe(false);
  });
});
