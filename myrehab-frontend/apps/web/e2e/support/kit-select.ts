import type { Locator } from "@playwright/test";

/**
 * Choose an option in the workspace kit's Select (components/uz/ui/select.tsx).
 *
 * The kit Select is a Base UI listbox, not a native <select>, so Playwright's
 * `locator.selectOption()` no longer applies. This opens the trigger the
 * label points at and clicks the option — by its submitted value (every kit
 * option carries `data-value`), or by its visible label, mirroring the two
 * forms `selectOption` accepted.
 */
export async function chooseOption(trigger: Locator, choice: string | { label: string }): Promise<void> {
  await trigger.click();
  const page = trigger.page();
  const option =
    typeof choice === "string"
      ? page.locator(`[role="option"][data-value="${choice.replaceAll('"', '\\"')}"]`)
      : page.getByRole("option", { name: choice.label, exact: true });
  await option.click();
}

/**
 * How many options the kit Select behind `trigger` offers (disabled ones
 * included, as a native <select>'s `option` count did). Opens the list,
 * counts, and closes it again with Escape.
 */
export async function optionCount(trigger: Locator): Promise<number> {
  await trigger.click();
  const page = trigger.page();
  const options = page.locator('[role="option"]');
  await options.first().waitFor({ state: "visible" }).catch(() => undefined);
  const count = await options.count();
  await page.keyboard.press("Escape");
  return count;
}

/**
 * The submitted value of the kit Select behind `trigger` — what a native
 * <select>'s `toHaveValue` read. Opens the list, reads the selected option's
 * `data-value`, and closes it again with Escape.
 */
export async function selectedValue(trigger: Locator): Promise<string | null> {
  await trigger.click();
  const page = trigger.page();
  // The patient picker retains a hidden selected option in the DOM. Read the open list only.
  const selected = page.locator('[role="option"][aria-selected="true"]:visible');
  await selected.first().waitFor({ state: "visible" });
  const value = await selected.first().getAttribute("data-value");
  await page.keyboard.press("Escape");
  return value;
}
