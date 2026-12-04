import { expect, type Page, type TestInfo } from '@playwright/test';
import { PNG } from 'pngjs';

type Rgb = { r: number; g: number; b: number; a: number };

type PaintedText = {
  id: string;
  label: string;
  color: string;
  fontSize: number;
  fontWeight: number;
  rects: Array<{ x: number; y: number; width: number; height: number }>;
};

export type PaintedContrastResult = {
  label: string;
  ratio: number;
  required: number;
  sampledGlyphPixels: number;
  foreground: string;
  worstBackground: string;
};

const MARKER = 'data-painted-contrast-text';
const HIDE_STYLE_ID = 'painted-contrast-hide-text';

function parseColor(value: string): Rgb {
  const numbers = value.match(/[\d.]+/g)?.map(Number) ?? [];
  if (numbers.length < 3) throw new Error(`Unsupported rendered color: ${value}`);
  return { r: numbers[0], g: numbers[1], b: numbers[2], a: numbers[3] ?? 1 };
}

function luminance({ r, g, b }: Rgb) {
  const linear = [r, g, b].map((channel) => {
    const value = channel / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function composite(foreground: Rgb, background: Rgb): Rgb {
  return {
    r: foreground.r * foreground.a + background.r * (1 - foreground.a),
    g: foreground.g * foreground.a + background.g * (1 - foreground.a),
    b: foreground.b * foreground.a + background.b * (1 - foreground.a),
    a: 1,
  };
}

function contrast(foreground: Rgb, background: Rgb) {
  const fg = luminance(composite(foreground, background));
  const bg = luminance(background);
  return (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
}

function pixelAt(png: PNG, cssX: number, cssY: number, scaleX: number, scaleY: number): Rgb {
  const x = Math.min(png.width - 1, Math.max(0, Math.floor(cssX * scaleX)));
  const y = Math.min(png.height - 1, Math.max(0, Math.floor(cssY * scaleY)));
  const index = (png.width * y + x) * 4;
  return {
    r: png.data[index],
    g: png.data[index + 1],
    b: png.data[index + 2],
    a: png.data[index + 3] / 255,
  };
}

function colorLabel(color: Rgb) {
  return `rgb(${Math.round(color.r)}, ${Math.round(color.g)}, ${Math.round(color.b)})`;
}

/**
 * Measures text against the pixels the browser actually painted behind its
 * glyphs. Axe computes CSS colors and intentionally cannot resolve gradients;
 * this oracle does not use axe's result or pretend that it can.
 *
 * It takes two stable screenshots: the rendered page and the same page with
 * only gradient-backed text made transparent. Changed pixels inside each text
 * range identify real glyph coverage; the transparent frame supplies the
 * actual composited background pixel at each of those positions. The worst
 * WCAG ratio across the glyph is asserted.
 */
export async function auditPaintedGradientContrast(
  page: Page,
  testInfo: TestInfo,
  evidenceName: string,
  options: { requireGradientText?: boolean } = {},
): Promise<PaintedContrastResult[]> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addStyleTag({
    content:
      '*,*::before,*::after{animation-delay:0s!important;animation-duration:0s!important;caret-color:transparent!important;transition:none!important}',
  });
  await page.evaluate(async () => {
    await document.fonts.ready;
    window.scrollTo(0, 0);
  });

  const targets = await page.evaluate(({ marker }) => {
    const alpha = (color: string) => Number(color.match(/[\d.]+/g)?.[3] ?? 1);
    const hasGradientBackdrop = (start: Element) => {
      for (let node: Element | null = start; node; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (/gradient\(/i.test(style.backgroundImage)) return true;
        if (alpha(style.backgroundColor) >= 0.98) return false;
      }
      return false;
    };
    const visible = (element: HTMLElement) => {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0 && rect.width > 0 && rect.height > 0;
    };

    const elements = [...document.querySelectorAll<HTMLElement>('body *')].filter((element) => {
      if (!visible(element) || !hasGradientBackdrop(element)) return false;
      return [...element.childNodes].some(
        (node) => node.nodeType === Node.TEXT_NODE && Boolean(node.textContent?.trim()),
      );
    });

    return elements.map((element, index) => {
      const id = String(index);
      element.setAttribute(marker, id);
      const style = getComputedStyle(element);
      const rects = [...element.childNodes]
        .filter((node) => node.nodeType === Node.TEXT_NODE && Boolean(node.textContent?.trim()))
        .flatMap((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          return [...range.getClientRects()].map((rect) => ({
            x: rect.x + window.scrollX,
            y: rect.y + window.scrollY,
            width: rect.width,
            height: rect.height,
          }));
        });
      return {
        id,
        label: (element.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 100),
        color: style.color,
        fontSize: Number.parseFloat(style.fontSize),
        fontWeight: Number.parseInt(style.fontWeight, 10) || 400,
        rects,
      };
    });
  }, { marker: MARKER }) as PaintedText[];

  if (options.requireGradientText ?? true) {
    expect(targets.length, `${evidenceName} must contain rendered gradient-backed text`).toBeGreaterThan(0);
  }

  const dimensions = await page.evaluate(() => ({
    width: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth),
    height: Math.max(document.documentElement.scrollHeight, document.body.scrollHeight),
  }));
  const renderedBuffer = await page.screenshot({ fullPage: true, animations: 'disabled' });
  await testInfo.attach(`${evidenceName}-rendered`, { body: renderedBuffer, contentType: 'image/png' });

  // A state with no gradient-backed text is a valid result, not evidence that
  // gradient contrast passed. Its rendered frame is still retained for the
  // light/dark + locale visual matrix, and the caller explicitly decides
  // whether a gradient target was expected for that page type.
  if (targets.length === 0) return [];

  await page.addStyleTag({
    content: `[${MARKER}]{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}`,
  }).then(async (style) => style.evaluate((node, id) => { (node as HTMLStyleElement).id = id; }, HIDE_STYLE_ID));
  const backgroundBuffer = await page.screenshot({ fullPage: true, animations: 'disabled' });

  const rendered = PNG.sync.read(renderedBuffer);
  const background = PNG.sync.read(backgroundBuffer);
  expect({ width: rendered.width, height: rendered.height }).toEqual({
    width: background.width,
    height: background.height,
  });
  const scaleX = rendered.width / dimensions.width;
  const scaleY = rendered.height / dimensions.height;

  const results = targets.map((target) => {
    const foreground = parseColor(target.color);
    let worstRatio = Number.POSITIVE_INFINITY;
    let worstBackground: Rgb | null = null;
    let sampledGlyphPixels = 0;

    for (const rect of target.rects) {
      const xStart = Math.floor(rect.x * scaleX);
      const xEnd = Math.ceil((rect.x + rect.width) * scaleX);
      const yStart = Math.floor(rect.y * scaleY);
      const yEnd = Math.ceil((rect.y + rect.height) * scaleY);
      for (let pixelY = yStart; pixelY < yEnd; pixelY += 1) {
        for (let pixelX = xStart; pixelX < xEnd; pixelX += 1) {
          const cssX = (pixelX + 0.5) / scaleX;
          const cssY = (pixelY + 0.5) / scaleY;
          const visiblePixel = pixelAt(rendered, cssX, cssY, scaleX, scaleY);
          const backgroundPixel = pixelAt(background, cssX, cssY, scaleX, scaleY);
          const delta =
            Math.abs(visiblePixel.r - backgroundPixel.r) +
            Math.abs(visiblePixel.g - backgroundPixel.g) +
            Math.abs(visiblePixel.b - backgroundPixel.b);
          if (delta < 12) continue;
          sampledGlyphPixels += 1;
          const ratio = contrast(foreground, backgroundPixel);
          if (ratio < worstRatio) {
            worstRatio = ratio;
            worstBackground = backgroundPixel;
          }
        }
      }
    }

    expect(sampledGlyphPixels, `No painted glyph pixels found for “${target.label}”`).toBeGreaterThan(0);
    const required = target.fontSize >= 24 || (target.fontSize >= 18.66 && target.fontWeight >= 700) ? 3 : 4.5;
    return {
      label: target.label,
      ratio: Number(worstRatio.toFixed(2)),
      required,
      sampledGlyphPixels,
      foreground: target.color,
      worstBackground: colorLabel(worstBackground!),
    };
  });

  await page.locator(`#${HIDE_STYLE_ID}`).evaluate((node) => node.remove());
  await page.locator(`[${MARKER}]`).evaluateAll((elements, marker) => {
    for (const element of elements) element.removeAttribute(marker);
  }, MARKER);

  const failures = results.filter((result) => result.ratio + 0.005 < result.required);
  expect(
    failures,
    `${evidenceName} painted-gradient contrast failures:\n${failures
      .map((item) => `“${item.label}”: ${item.ratio}:1 < ${item.required}:1 (${item.foreground} on ${item.worstBackground})`)
      .join('\n')}`,
  ).toEqual([]);
  return results;
}
