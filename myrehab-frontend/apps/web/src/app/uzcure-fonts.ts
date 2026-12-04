import { DM_Mono } from 'next/font/google';
import localFont from 'next/font/local';

/**
 * The three faces the UzCure redesign is drawn in.
 *
 * `uzcure-static/css/tokens.css` declares them as three families —
 * "Inter" (28pt optical size), "Inter Display" (24pt) and "DM Mono" — and the
 * markup asks for them through `--font-sans`, `--font-display` and
 * `--font-mono`. Those two Inter optical sizes are genuinely different
 * drawings, not two weights of one file, so both ship rather than collapsing
 * into the `next/font/google` Inter the workspace already loads.
 *
 * The .ttf files are the ones the design was exported with
 * (`uzcure-static/fonts/`), served through `next/font/local` so the pages are
 * self-hosted and carry no layout shift. DM Mono comes from Google Fonts at
 * the single weight the design uses, exactly as the static page requests it.
 *
 * The variables are attached on <html> (app/layout.tsx): the landing, the
 * sign-in page and the clinical workspace (`.uz-app`) all draw in these faces.
 * The landing and login layouts still re-attach them on their own roots.
 */
export const uzcureSans = localFont({
  variable: '--font-uzcure-sans',
  display: 'swap',
  src: [
    { path: '../fonts/uzcure/Inter_28pt-Regular.ttf', weight: '400', style: 'normal' },
    { path: '../fonts/uzcure/Inter_28pt-Medium.ttf', weight: '500', style: 'normal' },
    { path: '../fonts/uzcure/Inter_28pt-SemiBold.ttf', weight: '600', style: 'normal' },
  ],
});

export const uzcureDisplay = localFont({
  variable: '--font-uzcure-display',
  display: 'swap',
  src: [
    { path: '../fonts/uzcure/Inter_24pt-Regular.ttf', weight: '400', style: 'normal' },
    { path: '../fonts/uzcure/Inter_24pt-Medium.ttf', weight: '500', style: 'normal' },
    { path: '../fonts/uzcure/Inter_24pt-SemiBold.ttf', weight: '600', style: 'normal' },
  ],
});

export const uzcureMono = DM_Mono({
  variable: '--font-uzcure-mono',
  weight: '500',
  subsets: ['latin'],
  display: 'swap',
});

/** The class the landing and login roots wear so the three variables resolve. */
export const uzcureFontClass = `${uzcureSans.variable} ${uzcureDisplay.variable} ${uzcureMono.variable}`;
