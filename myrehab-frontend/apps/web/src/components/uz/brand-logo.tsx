import Image from "next/image";

import { cn } from "@/lib/utils";

const publicBasePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * The verified UzCure mark; never substitute a CSS-drawn approximation.
 *
 * The square mark from the approved redesign (public/uzcure/logo.svg, wordmark
 * removed by scripts/build-uzcure-icons.mjs), which is also what the browser
 * tab, the home screen and the PWA manifest carry — one symbol everywhere.
 *
 * ITS PREDECESSOR WAS THE WRONG SHAPE, TWICE OVER. The old asset was a 293x222
 * PNG declared here as `293x278`, so next/image reserved an aspect ratio the
 * file never had; and `.brand-mark` boxes it at 38x38, so a 1.32:1 image was
 * letterboxed inside a square and drew at roughly three quarters of the size
 * the layout allowed for it. This mark is 1:1, so the box is the mark.
 */
export function BrandLogo({ className }: { className?: string }) {
  return (
    <Image
      className={cn("uzcure-brand-logo", className)}
      src={`${publicBasePath}/uzcure/mark.svg`}
      width={98}
      height={98}
      unoptimized
      alt=""
      aria-hidden="true"
    />
  );
}
