import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { Button as BaseButton } from "@base-ui/react/button";

import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-extrabold tracking-[-0.01em] transition-colors focus-visible:outline focus-visible:outline-3 focus-visible:outline-offset-3 focus-visible:outline-[var(--focus)] disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        // Use the public surface token explicitly. `text-white` was not emitted
        // by the Tailwind v4 token build, leaving primary action text the same
        // colour as its navy background on the rendered landing page.
        primary: "marketing-primary-action bg-[var(--ink)] shadow-[0_12px_30px_rgba(23,63,58,.16)] hover:bg-[#24554e]",
        secondary: "border border-[var(--line-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--sage-soft)]",
        quiet: "text-[var(--soft)] hover:bg-[var(--sage-soft)] hover:text-[var(--ink)]",
      },
      size: {
        default: "h-11",
        compact: "h-11 min-h-11 rounded-lg px-3 text-xs",
      },
    },
    defaultVariants: { variant: "primary", size: "default" },
  },
);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants>;

export function Button({ className, variant, size, type = "button", ...props }: ButtonProps) {
  return (
    <BaseButton
      data-slot="button"
      type={type}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}
