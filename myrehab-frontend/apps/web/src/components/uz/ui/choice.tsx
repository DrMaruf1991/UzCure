/**
 * Align UI selection controls: Checkbox, Radio, RadioGroup, Switch,
 * SegmentedControl.
 *
 * All of them are native inputs. The 16px box/disc, the checked fill and the
 * switch track come from the workspace stylesheet (uzcure-theme.css, "ALIGN UI
 * CHECKBOX AND RADIO" and ".uz-switch"), so a raw checkbox elsewhere in the
 * product looks identical. Each labelled control is a 40px row: the visible
 * box is Align UI's 16px, the TARGET is the whole row, which is what the
 * workspace's 40px target floor measures.
 */
import { useId, type InputHTMLAttributes, type ReactNode } from "react";

import { cn } from "@/lib/utils";

type ChoiceProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & {
  label?: ReactNode;
  description?: ReactNode;
};

function ChoiceRow({
  type,
  label,
  description,
  className,
  id,
  inputClassName,
  role,
  ...props
}: ChoiceProps & { type: "checkbox" | "radio"; inputClassName?: string }) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const descriptionId = description ? `${inputId}-description` : undefined;
  const input = (
    <input
      id={inputId}
      type={type}
      role={role}
      aria-describedby={descriptionId}
      // The input is a 40px target that gives 12px back on each side (theme
      // "ALIGN UI CHECKBOX, RADIO AND SWITCH"); beside two lines of text its
      // 16px box is nudged down to sit on the first line.
      className={cn(description && "mt-[-0.625rem]", inputClassName)}
      {...props}
    />
  );
  if (!label) return input;
  return (
    <label
      htmlFor={inputId}
      data-choice-row=""
      className={cn(
        "flex min-h-10 cursor-pointer items-start gap-2 py-2.5 text-sm text-foreground has-disabled:cursor-not-allowed has-disabled:text-disabled",
        !description && "items-center",
        className,
      )}
    >
      {input}
      <span className="min-w-0">
        <span className="block font-medium">{label}</span>
        {description ? (
          <span id={descriptionId} className="mt-0.5 block text-xs text-muted-foreground">
            {description}
          </span>
        ) : null}
      </span>
    </label>
  );
}

export function Checkbox(props: ChoiceProps) {
  return <ChoiceRow type="checkbox" {...props} />;
}

export function Radio(props: ChoiceProps) {
  return <ChoiceRow type="radio" {...props} />;
}

/** Align UI Switch (28x16 track, 12px thumb) as a native checkbox with role=switch. */
export function Switch({ className, ...props }: ChoiceProps) {
  return <ChoiceRow type="checkbox" role="switch" inputClassName="uz-switch" className={className} {...props} />;
}

/** A labelled group of radios. The legend is the group's accessible name. */
export function RadioGroup({
  legend,
  hint,
  className,
  orientation = "vertical",
  children,
}: {
  legend?: ReactNode;
  hint?: ReactNode;
  className?: string;
  orientation?: "vertical" | "horizontal";
  children: ReactNode;
}) {
  return (
    <fieldset className={cn("grid min-w-0 gap-1", className)}>
      {legend ? <legend className="mb-1 text-sm font-medium text-foreground">{legend}</legend> : null}
      {hint ? <p className="-mt-1 mb-1 text-xs text-muted-foreground">{hint}</p> : null}
      <div className={cn(orientation === "horizontal" ? "flex flex-wrap gap-x-5" : "grid")}>{children}</div>
    </fieldset>
  );
}

/**
 * Align UI SegmentedControl: a weak-ground track holding options, the active
 * one lifted onto a white chip with the toggle shadow. It is a radio group
 * underneath, so arrow keys move between options and a form submits the value.
 */
export function SegmentedControl<T extends string>({
  name,
  value,
  onChange,
  options,
  label,
  className,
  size = "md",
}: {
  name?: string;
  value: T;
  onChange: (value: T) => void;
  options: ReadonlyArray<{ value: T; label: ReactNode; icon?: ReactNode; disabled?: boolean }>;
  /** Accessible name of the group. */
  label: string;
  className?: string;
  size?: "md" | "sm";
}) {
  const autoName = useId();
  const groupName = name ?? autoName;
  return (
    <div
      role="radiogroup"
      aria-label={label}
      // Options share the width equally but never shrink below their own
      // label; when the labels cannot fit (a phone, a long translation) the
      // track scrolls sideways instead of overlapping them.
      className={cn("uz-segmented grid auto-cols-[minmax(max-content,1fr)] grid-flow-col gap-1 overflow-x-auto rounded-[10px] bg-weak p-1 [scrollbar-width:none]", className)}
    >
      {options.map((option) => (
        <label
          key={option.value}
          data-choice-option={option.value}
          className={cn(
            "relative flex cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 text-sm font-medium whitespace-nowrap text-soft-foreground transition-[color,background-color,box-shadow] duration-300 ease-out hover:text-muted-foreground has-checked:bg-surface-1 has-checked:text-foreground has-checked:shadow-toggle has-disabled:cursor-not-allowed has-disabled:opacity-50 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-ring [&_svg]:size-4",
            size === "md" ? "min-h-10" : "min-h-9",
          )}
        >
          <input
            type="radio"
            name={groupName}
            value={option.value}
            checked={value === option.value}
            disabled={option.disabled}
            onChange={() => onChange(option.value)}
            // clip-path, not sr-only: the target-size sweeps exempt only a
            // clipped control; the whole label is the 40px target.
            className="absolute size-px overflow-hidden whitespace-nowrap [clip-path:inset(50%)]"
          />
          {option.icon}
          {option.label}
        </label>
      ))}
    </div>
  );
}

/**
 * Choice cards: a radio group whose options are cards — an icon or a small
 * preview, a label and a line of description — for choices a reader should
 * see side by side (theme, language). Native radios underneath, like every
 * control in this file: arrow keys move, a form submits the value.
 */
export function ChoiceCards<T extends string>({
  name,
  value,
  onChange,
  options,
  label,
  className,
}: {
  name?: string;
  value: T | null;
  onChange: (value: T) => void;
  options: ReadonlyArray<{ value: T; label: ReactNode; description?: ReactNode; icon?: ReactNode; preview?: ReactNode; lang?: string; disabled?: boolean }>;
  /** Accessible name of the group. */
  label: string;
  className?: string;
}) {
  const autoName = useId();
  const groupName = name ?? autoName;
  return (
    <div role="radiogroup" aria-label={label} className={cn("grid gap-3 sm:grid-cols-2 xl:grid-cols-3", className)}>
      {options.map((option) => (
        <label
          key={option.value}
          className="group/card relative grid cursor-pointer content-start gap-3 rounded-xl bg-surface-1 p-3 ring-1 ring-line ring-inset transition-[box-shadow,background-color] duration-200 hover:bg-weak has-checked:bg-primary-soft/40 has-checked:ring-2 has-checked:ring-primary has-disabled:cursor-not-allowed has-disabled:opacity-50 has-focus-visible:shadow-focus-neutral"
        >
          <input
            type="radio"
            name={groupName}
            value={option.value}
            checked={value === option.value}
            disabled={option.disabled}
            onChange={() => onChange(option.value)}
            className="absolute size-px overflow-hidden whitespace-nowrap [clip-path:inset(50%)]"
          />
          {option.preview}
          <span className="flex items-center gap-3">
            {option.icon ? (
              <span aria-hidden="true" className="grid size-9 shrink-0 place-content-center rounded-md bg-weak text-soft-foreground transition-colors group-has-checked/card:bg-surface-1 group-has-checked/card:text-primary [&_svg]:size-[1.125rem]">
                {option.icon}
              </span>
            ) : null}
            <span className="grid min-w-0 flex-1">
              <span className="text-label-sm text-foreground" lang={option.lang}>
                {option.label}
              </span>
              {option.description ? <span className="text-paragraph-xs text-muted-foreground">{option.description}</span> : null}
            </span>
            <span
              aria-hidden="true"
              className="grid size-5 shrink-0 place-content-center rounded-full ring-1 ring-line-strong ring-inset transition-colors group-has-checked/card:bg-primary group-has-checked/card:ring-primary"
            >
              <span className="size-2 rounded-full bg-surface-1 opacity-0 transition-opacity group-has-checked/card:opacity-100" />
            </span>
          </span>
        </label>
      ))}
    </div>
  );
}
