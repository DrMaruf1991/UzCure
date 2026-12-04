"use client";

/**
 * Align UI form fields: Label, Hint, Field, Input, SearchInput, Textarea, Select.
 *
 * Select is the one exception to "native element" below: it is Base UI
 * (./select.tsx), because a native popup cannot carry icons, descriptions,
 * groups or a search field.
 *
 * Every control here is the NATIVE element. Its look — rest, hover, focus,
 * invalid, disabled — comes from the workspace field rules in
 * uzcure-theme.css (the "ALIGN UI FIELD STATES" block), which reach raw
 * markup too, so a shared field and a hand-written one can never drift apart.
 * These components add what the stylesheet cannot: the label/hint/error
 * wiring (ids, aria-describedby, aria-invalid) and the icon/affix layout.
 */
import { useId, useState, type InputHTMLAttributes, type ReactNode, type Ref, type TextareaHTMLAttributes } from "react";
import { NumberField } from "@base-ui/react/number-field";
import { AlertCircle, FileText, Info, Minus, Plus, Search, UploadCloud, X } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { kitCopy } from "@/lib/kit-copy";

import { cn } from "@/lib/utils";

/* ----------------------------------------------------------------- label -- */

export function Label({
  className,
  required,
  optional,
  children,
  ...props
}: React.LabelHTMLAttributes<HTMLLabelElement> & { required?: boolean; optional?: ReactNode }) {
  const label = (
    <label className={cn("text-sm font-medium text-foreground", className)} {...props}>
      {children}
    </label>
  );
  if (!required && !optional) return label;
  // The required mark and the optional note sit BESIDE the <label>, never
  // inside it: the label's text is the control's accessible name, and a
  // trailing "*" there made exact label lookups (and screen readers) read
  // "Name *" for a field called "Name".
  return (
    <span className="inline-flex items-center gap-1">
      {label}
      {required ? (
        <span aria-hidden="true" className="text-sm font-medium text-primary">
          *
        </span>
      ) : null}
      {optional ? <span className="text-sm text-muted-foreground">{optional}</span> : null}
    </span>
  );
}

/** Align UI Hint: 12px, an optional leading icon, error tone when invalid. */
export function Hint({ className, tone = "neutral", children, ...props }: React.HTMLAttributes<HTMLParagraphElement> & { tone?: "neutral" | "error" }) {
  const Icon = tone === "error" ? AlertCircle : Info;
  return (
    <p className={cn("flex items-start gap-1 text-xs", tone === "error" ? "text-danger" : "text-muted-foreground", className)} {...props}>
      <Icon aria-hidden="true" className="mt-px size-3.5 shrink-0" />
      <span className="min-w-0">{children}</span>
    </p>
  );
}

/**
 * A labelled control with its hint and error, wired by id. The child receives
 * the ids through a render function so the native element carries
 * aria-describedby / aria-invalid itself — the assistive-technology contract
 * lives on the control, not on a wrapper.
 */
export function Field({
  label,
  hint,
  error,
  required,
  optional,
  className,
  children,
}: {
  label?: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
  optional?: ReactNode;
  className?: string;
  children: (control: { id: string; "aria-describedby"?: string; "aria-invalid"?: true; required?: boolean }) => ReactNode;
}) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [errorId, hintId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cn("grid min-w-0 content-start gap-1.5", className)}>
      {label ? (
        <Label htmlFor={id} required={required} optional={optional}>
          {label}
        </Label>
      ) : null}
      {children({ id, "aria-describedby": describedBy, "aria-invalid": error ? true : undefined, required })}
      {error ? (
        <Hint id={errorId} tone="error" role="alert">
          {error}
        </Hint>
      ) : hint ? (
        <Hint id={hintId}>{hint}</Hint>
      ) : null}
    </div>
  );
}

/* ----------------------------------------------------------------- input -- */

type InputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "size" | "prefix"> & {
  ref?: Ref<HTMLInputElement>;
  /** Leading icon, drawn inside the field at 20px in the soft/sub icon colour. */
  icon?: ReactNode;
  /** Leading text inside the field: a dialling code, a currency ("+998"). */
  prefix?: ReactNode;
  /** Trailing content inside the field: a unit, a kbd hint, a clear button. */
  trailing?: ReactNode;
  /** md 40px (default) · lg 44px. */
  size?: "md" | "lg";
  wrapperClassName?: string;
};

/**
 * Align UI Input (medium, 40px). The field rules style the element itself;
 * an icon or trailing affix is positioned over it and the element's padding
 * makes room, so the whole row is still ONE native input for focus, autofill
 * and form submission.
 */
export function Input({ icon, prefix, trailing, size = "md", className, wrapperClassName, ...props }: InputProps) {
  const height = size === "lg" ? "h-11" : "h-10";
  if (!icon && !trailing && !prefix) return <input className={cn(height, "w-full px-3", className)} {...props} />;
  return (
    <div className={cn("group/input relative min-w-0", wrapperClassName)}>
      {icon ? (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-3 grid place-content-center text-soft-foreground transition-colors duration-200 group-focus-within/input:text-muted-foreground group-hover/input:text-muted-foreground [&_svg]:size-5"
        >
          {icon}
        </span>
      ) : prefix ? (
        <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 left-3 flex items-center text-sm text-soft-foreground">
          {prefix}
        </span>
      ) : null}
      <input className={cn(height, "block w-full px-3", icon && "pl-10", prefix && !icon && "pl-14", trailing && "pr-10", className)} {...props} />
      {trailing ? <span className="absolute inset-y-0 right-2 flex items-center text-sm text-muted-foreground">{trailing}</span> : null}
    </div>
  );
}

/** A search field: type=search, a leading magnifier, and the right keyboard. */
export function SearchInput({ className, ...props }: Omit<InputProps, "icon" | "type">) {
  return <Input type="search" inputMode="search" autoComplete="off" icon={<Search />} className={className} {...props} />;
}

/* -------------------------------------------------------------- textarea -- */

export function Textarea({ className, rows = 4, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={rows} className={cn("min-h-24 w-full resize-y px-3 py-2.5", className)} {...props} />;
}

/* ---------------------------------------------------------------- select -- */

/* The Align UI Select on Base UI (./select.tsx). Re-exported here so the
   field family keeps one import path; it accepts the native select's props
   and <option> children unchanged. */
export { Select, type SelectOption, type SelectGroup, type SelectProps } from "./select";

/* Date, time and date-time pickers and the Calendar (./date-picker.tsx,
   ./calendar.tsx): the replacements for <input type="date" | "time" |
   "datetime-local">, with the same value strings and a typeable field. */
export {
  Calendar,
  DatePicker,
  DateTimePicker,
  TimePicker,
  type CalendarProps,
  type CalendarRange,
  type DatePickerProps,
  type DateTimePickerProps,
  type TimePickerProps,
} from "./date-picker";

/* ----------------------------------------------------------- number -- */

/**
 * A number with steppers (Base UI NumberField): typing, arrow keys and the
 * − / + buttons all go through one parser, and the value is clamped to
 * min/max. `unit` sits inside the field after the figure.
 */
export function NumberInput({
  id,
  name,
  value,
  defaultValue,
  onValueChange,
  min,
  max,
  step = 1,
  unit,
  disabled,
  required,
  className,
  ...aria
}: {
  id?: string;
  name?: string;
  value?: number | null;
  defaultValue?: number;
  onValueChange?: (value: number | null) => void;
  min?: number;
  max?: number;
  step?: number;
  unit?: ReactNode;
  disabled?: boolean;
  required?: boolean;
  className?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
  "aria-label"?: string;
}) {
  const { lang } = useLanguage();
  const copy = kitCopy[lang];
  const stepper =
    "grid size-10 shrink-0 place-content-center text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground data-disabled:pointer-events-none data-disabled:text-disabled [&_svg]:size-4.5";
  return (
    <NumberField.Root
      id={id}
      name={name}
      value={value}
      defaultValue={defaultValue}
      onValueChange={(next) => onValueChange?.(next)}
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      required={required}
      className={cn("min-w-0", className)}
    >
      <NumberField.Group className="flex h-10 w-full min-w-0 items-stretch overflow-hidden rounded-[10px] bg-surface-1 shadow-regular-xs ring-1 ring-line ring-inset transition duration-200 ease-out focus-within:shadow-focus-neutral focus-within:ring-strong">
        <NumberField.Decrement aria-label={copy.decrease} className={cn(stepper, "border-r border-line")}>
          <Minus aria-hidden="true" />
        </NumberField.Decrement>
        <div className="flex min-w-0 flex-1 items-center">
          <NumberField.Input {...aria} className="uz-number-input tabular h-full w-full min-w-0 px-3 text-center text-sm text-foreground" />
          {unit ? <span className="pointer-events-none pr-3 text-sm text-soft-foreground">{unit}</span> : null}
        </div>
        <NumberField.Increment aria-label={copy.increase} className={cn(stepper, "border-l border-line")}>
          <Plus aria-hidden="true" />
        </NumberField.Increment>
      </NumberField.Group>
    </NumberField.Root>
  );
}

/* ------------------------------------------------------------- files -- */

/**
 * Drop area + file list. The native <input type="file"> stays the control
 * (keyboard, screen readers, the platform picker); the area around it adds
 * drag-and-drop and lists what was chosen, each with its own remove button.
 * It reports files; uploading them is the caller's.
 */
export function FileDropzone({
  id,
  accept,
  multiple = false,
  files,
  onFilesChange,
  hint,
  disabled,
  className,
  ...aria
}: {
  id?: string;
  accept?: string;
  multiple?: boolean;
  files: File[];
  onFilesChange: (files: File[]) => void;
  hint?: ReactNode;
  disabled?: boolean;
  className?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
}) {
  const { lang } = useLanguage();
  const copy = kitCopy[lang];
  const autoId = useId();
  const inputId = id ?? autoId;
  const [dragging, setDragging] = useState(false);
  const add = (list: FileList | null) => {
    if (!list || disabled) return;
    const next = Array.from(list);
    onFilesChange(multiple ? [...files, ...next] : next.slice(0, 1));
  };
  /* The size in the reader's number format and unit ("1,5 МБ"), never "1.5 MB" in every language. */
  const size = (bytes: number) => bytes >= 1048576
    ? copy.sizeMb.replace("{n}", formatNumber(lang, bytes / 1048576, { maximumFractionDigits: 1, minimumFractionDigits: 1 }))
    : copy.sizeKb.replace("{n}", formatNumber(lang, Math.max(1, Math.round(bytes / 1024))));
  return (
    <div className={cn("grid gap-3", className)}>
      <label
        htmlFor={inputId}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          add(event.dataTransfer.files);
        }}
        className={cn(
          "grid cursor-pointer justify-items-center gap-2 rounded-2xl border border-dashed border-line-strong bg-surface-1 px-5 py-6 text-center transition-colors duration-200 hover:bg-weak has-focus-visible:border-primary has-focus-visible:shadow-focus-primary",
          dragging && "border-primary bg-primary-soft",
          disabled && "pointer-events-none opacity-60",
        )}
      >
        <span aria-hidden="true" className="grid size-10 place-content-center rounded-full bg-surface-1 text-soft-foreground shadow-regular-xs ring-1 ring-inset ring-line">
          <UploadCloud className="size-5" />
        </span>
        <span className="text-label-sm text-foreground">{copy.dropFiles}</span>
        <span className="text-paragraph-xs text-muted-foreground">{hint ?? copy.dropFilesHint}</span>
        <span aria-hidden="true" className="mt-1 inline-flex h-8 items-center rounded-lg bg-surface-1 px-3 text-xs font-medium text-muted-foreground shadow-regular-xs ring-1 ring-inset ring-line">
          {copy.browse}
        </span>
        <input
          id={inputId}
          type="file"
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          onChange={(event) => {
            add(event.target.files);
            event.target.value = "";
          }}
          className="sr-only"
          {...aria}
        />
      </label>
      {files.length ? (
        <ul className="grid gap-2">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className="flex items-center gap-3 rounded-xl bg-surface-1 px-3 py-2.5 ring-1 ring-inset ring-line">
              <span aria-hidden="true" className="grid size-9 shrink-0 place-content-center rounded-lg bg-weak text-muted-foreground">
                <FileText className="size-4.5" />
              </span>
              <span className="grid min-w-0 flex-1">
                <span className="truncate text-sm font-medium text-foreground" title={file.name}>
                  {file.name}
                </span>
                <span className="tabular text-xs text-muted-foreground">{size(file.size)}</span>
              </span>
              <button
                type="button"
                onClick={() => onFilesChange(files.filter((_, i) => i !== index))}
                aria-label={`${copy.removeFile}: ${file.name}`}
                className="grid size-10 shrink-0 place-content-center rounded-lg text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-danger"
              >
                <X aria-hidden="true" className="size-4.5" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
