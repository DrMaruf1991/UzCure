import { expect, test } from "@playwright/test";

test("browser tab and landing header use the same canonical UzCure mark", async ({ page, request }) => {
  await page.goto("/");

  // The SVG mark is the first icon Next writes, so a browser that supports it
  // renders the tab crisp at any density; the 32 and 16 rasters follow as
  // fallbacks and each declares the size it actually is.
  const svgIcon = page.locator('link[rel="icon"][type="image/svg+xml"]');
  await expect(svgIcon).toHaveAttribute("href", "/uzcure/mark.svg");
  const pngIcon = page.locator('link[rel="icon"][sizes="32x32"]');
  await expect(pngIcon).toHaveAttribute("href", "/icons/favicon-32.png");
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute(
    "href",
    "/icons/apple-touch-icon.png",
  );

  // The landing header draws the full lockup — mark plus wordmark — from the
  // same source file the tab icon is generated from.
  const landingLogo = page.locator("[data-landing-logo]");
  await expect(landingLogo).toHaveAttribute("src", /\/uzcure\/logo-(white|dark)\.svg$/);

  const [markResponse, lockupResponse] = await Promise.all([
    request.get("/uzcure/mark.svg"),
    request.get("/uzcure/logo.svg"),
  ]);
  expect(markResponse.ok()).toBe(true);
  expect(lockupResponse.ok()).toBe(true);

  // The mark is the lockup's first four paths, unchanged: same geometry, same
  // fill. If the lockup is ever re-exported without regenerating the icon set,
  // these stop matching.
  const lockupPaths = (await lockupResponse.text()).match(/<path\b[^>]*d="([^"]+)"/g) ?? [];
  const markPaths = (await markResponse.text()).match(/<path\b[^>]*d="([^"]+)"/g) ?? [];
  expect(markPaths).toHaveLength(4);
  const geometry = (tag: string) => tag.match(/d="([^"]+)"/)?.[1] ?? "";
  expect(markPaths.map(geometry)).toEqual(lockupPaths.slice(0, 4).map(geometry));

  // Every raster the head and the manifest point at is served and is square.
  for (const [asset, size] of [
    ["/icons/favicon-16.png", 16],
    ["/icons/favicon-32.png", 32],
    ["/icons/apple-touch-icon.png", 180],
    ["/icons/icon-192.png", 192],
    ["/icons/icon-512.png", 512],
  ] as const) {
    const response = await request.get(asset);
    expect(response.ok(), `${asset} must be served`).toBe(true);
    const bytes = await response.body();
    expect(bytes.subarray(1, 4).toString(), `${asset} must be a PNG`).toBe("PNG");
    expect([bytes.readUInt32BE(16), bytes.readUInt32BE(20)], `${asset} dimensions`).toEqual([size, size]);
  }

  const conflictingIconRequests = await page.evaluate(() =>
    performance
      .getEntriesByType("resource")
      .map((entry) => entry.name)
      .filter((url) => /\/icon\.svg(?:\?|$)/.test(url)),
  );
  expect(conflictingIconRequests).toEqual([]);
});
