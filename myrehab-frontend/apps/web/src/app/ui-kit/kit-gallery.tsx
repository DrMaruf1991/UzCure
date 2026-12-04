"use client";

/**
 * The workspace component kit, every part in every state, on one page.
 *
 * This is the living reference for the Align UI migration: a part that is
 * not on this page is not part of the kit, and a screen that draws something
 * this page does not show is drawing a one-off. It renders inside `.uz-app`
 * so it wears exactly the tokens and field rules the dashboard does, and it
 * needs no session.
 */
import { useLanguage } from "@/lib/i18n";
import { useState } from "react";
import { Activity, AlertOctagon, AlertTriangle, Bell, CalendarDays, Download, FileText, Filter, Info, Plus, Settings, Trash2, Users } from "lucide-react";

import { Badge, Button, MetricTile, Panel, PanelBody, PanelHeader } from "@/components/uz/primitives";
import { EmptyState, ErrorState, LoadingState, Notice } from "@/components/uz/states";
import { DataTable } from "@/components/uz/table/data-table";
import type { ColumnSpec } from "@/components/uz/table/column-spec";
import { ThemeToggle } from "@/components/uz/theme-toggle";
import { Alert } from "@/components/uz/ui/alert";
import { Checkbox, ChoiceCards, Radio, RadioGroup, SegmentedControl, Switch } from "@/components/uz/ui/choice";
import { Calendar, DatePicker, DateTimePicker, Field, FileDropzone, Input, NumberInput, SearchInput, Select, Textarea, TimePicker, type CalendarRange } from "@/components/uz/ui/field";
import { PageSection, StatCard, StatStrip, Toolbar } from "@/components/uz/ui/layout";
import { useSpecialtyNames } from "@/lib/specialties";
import { DropdownCheckboxItem, DropdownItem, DropdownLabel, DropdownMenu, DropdownRadioGroup, DropdownRadioItem, DropdownSeparator, DropdownSubmenu } from "@/components/uz/ui/menu";
import { Drawer, Modal } from "@/components/uz/ui/modal";
import { Pagination } from "@/components/uz/ui/pagination";
import { Tabs } from "@/components/uz/ui/tabs";
import { notify, ToastProvider } from "@/components/uz/ui/toast";
import { Tooltip } from "@/components/uz/ui/tooltip";

type Row = { id: string; name: string; diagnosis: string; adherence: number; status: string };

const ROWS: Row[] = [
  { id: "1", name: "Dilnoza Rahimova", diagnosis: "Ischaemic stroke", adherence: 82, status: "active" },
  { id: "2", name: "Jasur Toshmatov", diagnosis: "Knee arthroplasty", adherence: 64, status: "review" },
  { id: "3", name: "Malika Yusupova", diagnosis: "Cardiac rehabilitation", adherence: 91, status: "active" },
  { id: "4", name: "Bekzod Karimov", diagnosis: "Lumbar disc herniation", adherence: 38, status: "risk" },
];


function Section({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <Panel>
      <PanelHeader title={title} description={description} />
      <PanelBody className="grid gap-6">{children}</PanelBody>
    </Panel>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-2">
      <p className="text-xs font-medium tracking-wide text-soft-foreground uppercase">{label}</p>
      <div className="flex flex-wrap items-center gap-3">{children}</div>
    </div>
  );
}

export function KitGallery() {
  const { t } = useLanguage();
  const [tab, setTab] = useState<"overview" | "patients" | "reports">("overview");
  const [pill, setPill] = useState<"day" | "week" | "month">("week");
  const [seg, setSeg] = useState<"list" | "grid">("list");
  const [visit, setVisit] = useState<"clinic" | "home" | "video">("clinic");
  const specialtyNames = useSpecialtyNames();
  const specialtyOptions = specialtyNames.keys.map((key) => ({ value: key, label: specialtyNames.label(key) ?? key }));
  const [page, setPage] = useState(3);
  const [modal, setModal] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [sw, setSw] = useState(true);
  const [priority, setPriority] = useState("high");
  const [files, setFiles] = useState<File[]>([]);
  const [shown, setShown] = useState({ diagnosis: true, adherence: false });
  const [sort, setSort] = useState<"newest" | "name">("newest");
  const [sized, setSized] = useState<"sm" | "md" | "lg" | "xl" | null>(null);
  const [visitDate, setVisitDate] = useState("2026-09-26");
  const [visitTime, setVisitTime] = useState("09:30");
  const [meeting, setMeeting] = useState("2026-09-28T14:00");
  const [day, setDay] = useState<string | null>("2026-09-26");
  const [span, setSpan] = useState<CalendarRange>({ start: "2026-09-14", end: "2026-09-20" });
  const weekend = (iso: string) => [0, 6].includes(new Date(`${iso}T00:00:00Z`).getUTCDay());

  const base = { unit: null, width: "10rem", hideable: false, importance: "clinical" as const };
  const columns: ColumnSpec<Row>[] = [
    { ...base, id: "name", labelKey: "kitName", labelFallback: "Patient", sourceField: "name", type: "text", align: "start", priority: 1, width: "14rem", importance: "identifying", sortValue: (r) => r.name, format: (r) => <span className="font-medium">{r.name}</span> },
    { ...base, id: "diagnosis", labelKey: "kitDiagnosis", labelFallback: "Diagnosis", sourceField: "diagnosis", type: "text", align: "start", priority: 2, width: "14rem", hideable: true, sortValue: (r) => r.diagnosis, format: (r) => r.diagnosis },
    { ...base, id: "adherence", labelKey: "kitAdherence", labelFallback: "Adherence", sourceField: "adherence", type: "ratio", align: "end", priority: 1, unit: "%", sortValue: (r) => r.adherence, format: (r) => `${r.adherence}%` },
    {
      ...base,
      id: "status",
      labelKey: "kitStatus",
      labelFallback: "Status",
      sourceField: "status",
      type: "enum",
      align: "start",
      priority: 1,
      sortValue: (r) => r.status,
      format: (r) =>
        r.status === "risk" ? <Badge tone="danger" dot>High risk</Badge> : r.status === "review" ? <Badge tone="warning" dot>Needs review</Badge> : <Badge tone="success" dot>Active</Badge>,
    },
  ];

  return (
    <ToastProvider>
      <main className="mx-auto grid w-full max-w-[1200px] gap-6 px-4 py-8 sm:px-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold tracking-wide text-primary uppercase">{t("uiKit.eyebrow", "UzCure · Align UI")}</p>
            <h1 className="mt-1 text-foreground">{t("uiKit.title", "Workspace component kit")}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{t("uiKit.lede", "Every shared part, in every state. Hover, focus (Tab) and click to see the interactions.")}</p>
          </div>
          <ThemeToggle />
        </header>

        <Section title="Buttons" description="variant × state. Focus with Tab to see the ring.">
          <Row label="Variants">
            <Button variant="primary"><Plus className="size-5" />Primary</Button>
            <Button variant="outline">Outline</Button>
            <Button variant="lighter">Lighter</Button>
            <Button variant="secondary">Secondary</Button>
            <Button variant="ghost">Ghost</Button>
            <Button variant="neutral">Neutral</Button>
            <Button variant="danger"><Trash2 className="size-5" />Danger</Button>
            <Button variant="danger-outline">Danger outline</Button>
          </Row>
          <Row label="Sizes & icon">
            <Button variant="primary">Medium</Button>
            <Button variant="primary" size="sm">Small</Button>
            <Button variant="secondary" size="icon" aria-label="Settings"><Settings className="size-5" /></Button>
            <Button variant="ghost" size="icon" aria-label="Download"><Download className="size-5" /></Button>
          </Row>
          <Row label="Disabled · pressed">
            <Button variant="primary" disabled>Primary</Button>
            <Button variant="secondary" disabled>Secondary</Button>
            <Button variant="secondary" aria-pressed="true"><Filter className="size-5" />Filter on</Button>
          </Row>
        </Section>

        <Section title="Form fields" description="rest · hover · focus · invalid · disabled">
          <div className="grid gap-5 md:grid-cols-2">
            <Field label="Full name" hint="As written in the patient's passport." required>
              {(p) => <Input placeholder="e.g. Dilnoza Rahimova" {...p} />}
            </Field>
            <Field label="Phone" error="Enter 9 digits after +998.">
              {(p) => <Input defaultValue="90 12" icon={<Users />} {...p} />}
            </Field>
            <Field label="Search patients">{(p) => <SearchInput placeholder="Search by name or diagnosis" {...p} />}</Field>
            <Field label="Clinic" optional="(optional)">
              {(p) => (
                <Select defaultValue="" {...p}>
                  <option value="" disabled>{t("uiKit.chooseClinic", "Choose a clinic")}</option>
                  <option>{t("uiKit.clinicTashkent", "Tashkent Rehab Centre")}</option>
                  <option>Samarkand Regional</option>
                </Select>
              )}
            </Field>
            <Field label="Disabled">{(p) => <Input disabled placeholder="Not editable" {...p} />}</Field>
            <Field label="Clinical note" hint="Visible to the care team only.">
              {(p) => <Textarea placeholder="Write a note…" {...p} />}
            </Field>
          </div>
        </Section>

        <Section title="Typography" description={"Align UI steps, consumed as text-<role>"}>
          <div className="grid gap-3">
            <p className="text-title-h4 text-foreground">Title H4</p>
            <p className="text-title-h5 text-foreground">Title H5</p>
            <p className="text-title-h6 text-foreground">Title H6</p>
            <p className="text-label-lg text-foreground">Label large</p>
            <p className="text-label-md text-foreground">Label medium</p>
            <p className="text-label-sm text-foreground">Label small</p>
            <p className="text-label-xs text-foreground">Label xsmall</p>
            <p className="text-paragraph-md text-muted-foreground">{"Paragraph medium — running text a clinician reads."}</p>
            <p className="text-paragraph-sm text-muted-foreground">{"Paragraph small — descriptions under titles and fields."}</p>
            <p className="text-paragraph-xs text-muted-foreground">{"Paragraph xsmall — hints and metadata."}</p>
            <p className="text-subheading-xs text-soft-foreground uppercase">Subheading</p>
          </div>
        </Section>

        <Section title="Select" description={"Base UI select: icons, descriptions, groups, search, sizes, states"}>
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            <Field label="Priority">
              {(p) => (
                <Select
                  {...p}
                  value={priority}
                  onValueChange={setPriority}
                  options={[
                    { value: "critical", label: "Critical", description: "Needs a decision now", icon: <AlertOctagon /> },
                    { value: "high", label: "High", description: "Review today", icon: <AlertTriangle /> },
                    { value: "normal", label: "Normal", description: "Routine follow-up", icon: <Info /> },
                  ]}
                />
              )}
            </Field>
            <Field label="Assignment" hint={"Grouped options."}>
              {(p) => (
                <Select
                  {...p}
                  placeholder="Choose a role"
                  defaultValue=""
                  options={[
                    { label: "Doctors", options: [{ value: "primary", label: "Primary physician" }, { value: "consulting", label: "Consulting physician" }] },
                    { label: "Care team", options: [{ value: "nurse", label: "Nurse" }, { value: "caregiver", label: "Caregiver" }] },
                  ]}
                />
              )}
            </Field>
            <Field label="Specialty" hint={"Searchable: type to filter."}>
              {(p) => <Select {...p} searchable placeholder="Choose a specialty" defaultValue="" options={specialtyOptions} />}
            </Field>
            <Field label="Large">
              {(p) => (
                <Select {...p} size="lg" defaultValue="week">
                  <option value="day">Today</option>
                  <option value="week">This week</option>
                  <option value="month">This month</option>
                </Select>
              )}
            </Field>
            <Field label="Invalid" error={"Choose where the visit takes place."}>
              {(p) => (
                <Select {...p} defaultValue="">
                  <option value="" disabled>{"Choose a place"}</option>
                  <option value="clinic">In clinic</option>
                  <option value="home">Home visit</option>
                </Select>
              )}
            </Field>
            <Field label="Disabled">
              {(p) => (
                <Select {...p} disabled defaultValue="a">
                  <option value="a">Not editable</option>
                </Select>
              )}
            </Field>
          </div>
        </Section>

        <Section title="Inputs" description={"sizes · prefix · number with steppers · file drop"}>
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            <Field label="Phone">{(p) => <Input {...p} prefix="+998" inputMode="tel" placeholder="90 123 45 67" />}</Field>
            <Field label="Large input">{(p) => <Input {...p} size="lg" placeholder="44px field" />}</Field>
            <Field label="Weight" hint={"Steppers, arrow keys, min 20, max 250."}>
              {(p) => <NumberInput {...p} defaultValue={72} min={20} max={250} unit="kg" />}
            </Field>
            <Field label="Visit date">{(p) => <DatePicker {...p} />}</Field>
            <Field label="Documents" className="md:col-span-2">
              {(p) => <FileDropzone {...p} multiple files={files} onFilesChange={setFiles} />}
            </Field>
          </div>
        </Section>

        <Section title="Date and time" description={"DatePicker · TimePicker · DateTimePicker · Calendar — type or pick; the popup opens below, flips above near the viewport foot, and aligns to either edge"}>
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            <Field label="Visit date" hint={`value: ${visitDate || "—"}`}>
              {(p) => <DatePicker {...p} className="kit-dp-value" value={visitDate} onValueChange={setVisitDate} />}
            </Field>
            <Field label="Empty" hint={"Type 26.09.2026 or 2026-09-26."}>
              {(p) => <DatePicker {...p} className="kit-dp-empty" />}
            </Field>
            <Field label="Start window" hint={"min 2026-09-21, max 2026-10-09, weekends off."}>
              {(p) => <DatePicker {...p} className="kit-dp-window" defaultValue="2026-09-23" min="2026-09-21" max="2026-10-09" isDisabled={weekend} />}
            </Field>
            <Field label="Opens above, end-aligned" hint={'side="top" align="end"'}>
              {(p) => <DatePicker {...p} className="kit-dp-top" side="top" align="end" defaultValue="2026-09-26" />}
            </Field>
            <Field label="Invalid" error={"Choose a date after the operation."}>
              {(p) => <DatePicker {...p} className="kit-dp-invalid" defaultValue="2026-09-01" />}
            </Field>
            <Field label="Disabled">{(p) => <DatePicker {...p} disabled defaultValue="2026-09-26" />}</Field>
            <Field label="Visit time" hint={`value: ${visitTime || "—"}`}>
              {(p) => <TimePicker {...p} className="kit-tp-value" value={visitTime} onValueChange={setVisitTime} />}
            </Field>
            <Field label="Every 15 minutes">{(p) => <TimePicker {...p} className="kit-tp-step" step={15} />}</Field>
            <Field label="Disabled time">{(p) => <TimePicker {...p} disabled defaultValue="18:00" />}</Field>
            <Field label="Case conference" hint={`value: ${meeting || "—"}`} className="md:col-span-2 xl:col-span-1">
              {(p) => <DateTimePicker {...p} className="kit-dtp-value" value={meeting} onValueChange={setMeeting} />}
            </Field>
          </div>
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            <div className="grid content-start gap-2">
              <p className="text-label-sm text-foreground">Calendar</p>
              <div className="w-fit rounded-xl p-3 ring-1 ring-line ring-inset">
                <Calendar value={day} onValueChange={setDay} />
              </div>
            </div>
            <div className="grid content-start gap-2">
              <p className="text-label-sm text-foreground">Range</p>
              <div className="w-fit rounded-xl p-3 ring-1 ring-line ring-inset">
                <Calendar mode="range" value={span} onValueChange={setSpan} />
              </div>
            </div>
            <div className="grid content-start gap-2">
              <p className="text-label-sm text-foreground">Bounded</p>
              <div className="w-fit rounded-xl p-3 ring-1 ring-line ring-inset">
                <Calendar defaultMonth="2026-09-01" min="2026-09-10" max="2026-09-24" isDisabled={weekend} />
              </div>
            </div>
          </div>
        </Section>

        <Section title="Dropdown menu" description={"items · descriptions · shortcuts · checkbox · radio · submenu"}>
          <Row label="Open">
            <DropdownMenu trigger={<Button variant="secondary">Actions</Button>} align="start">
              <DropdownLabel>Patient</DropdownLabel>
              <DropdownItem icon={<FileText />} description="Diagnosis, plan and history" shortcut="⌘O">Open chart</DropdownItem>
              <DropdownItem icon={<Download />} shortcut="⌘E">Export PDF</DropdownItem>
              <DropdownSubmenu icon={<Users />} label="Assign to">
                <DropdownItem>{"Dr. Anvar Karimov"}</DropdownItem>
                <DropdownItem>{"Dr. Kamola Tursunova"}</DropdownItem>
              </DropdownSubmenu>
              <DropdownSeparator />
              <DropdownItem icon={<Trash2 />} tone="danger">Remove</DropdownItem>
            </DropdownMenu>
            <DropdownMenu trigger={<Button variant="secondary"><Filter className="size-5" />Columns</Button>} align="start">
              <DropdownLabel>Show</DropdownLabel>
              <DropdownCheckboxItem checked={shown.diagnosis} onCheckedChange={(v) => setShown((c) => ({ ...c, diagnosis: v }))}>Diagnosis</DropdownCheckboxItem>
              <DropdownCheckboxItem checked={shown.adherence} onCheckedChange={(v) => setShown((c) => ({ ...c, adherence: v }))}>Adherence</DropdownCheckboxItem>
              <DropdownSeparator />
              <DropdownLabel>Sort</DropdownLabel>
              <DropdownRadioGroup value={sort} onValueChange={setSort}>
                <DropdownRadioItem value="newest">Newest first</DropdownRadioItem>
                <DropdownRadioItem value="name">By name</DropdownRadioItem>
              </DropdownRadioGroup>
            </DropdownMenu>
          </Row>
        </Section>

        <Section title="Layout" description={"PageSection · Toolbar · StatStrip"}>
          <PageSection title="Assigned patients" description={"A titled band of a page."} actions={<Button variant="primary" size="sm"><Plus className="size-4" />New plan</Button>}>
            <Toolbar
              search={<SearchInput placeholder="Search by name or ID" aria-label="Search" />}
              filters={<SegmentedControl label="View" value={seg} onChange={setSeg} options={[{ value: "list", label: "List" }, { value: "grid", label: "Grid" }]} className="w-44" />}
              actions={<Button variant="secondary" size="sm"><Download className="size-4" />Export</Button>}
            />
            <StatStrip className="sm:grid-cols-2 lg:grid-cols-4">
              <StatCard label="Assigned patients" hint="Active assignments" value={128} icon={<Users />} href="#" />
              <StatCard label="Needs review" hint="From today's triage" value={7} tone="violet" icon={<FileText />} href="#" />
              <StatCard label="High risk" hint="From today's triage" value={null} tone="danger" icon={<Activity />} />
              <StatCard label="Open alerts" hint="Loading" value={null} loading tone="warning" icon={<Bell />} />
            </StatStrip>
          </PageSection>
        </Section>

        <Section title="Empty states" description={"empty · no results · not reported · compact · error"}>
          <div className="grid gap-4 lg:grid-cols-3">
            <Panel>
              <EmptyState inline icon={<CalendarDays />} title="No visits today" description={"Scheduled home visits will appear here."} action={<Button variant="primary" size="sm"><Plus className="size-4" />{"Schedule a visit"}</Button>} />
            </Panel>
            <Panel>
              <EmptyState inline variant="no-results" onClearFilters={() => undefined} />
            </Panel>
            <Panel>
              <EmptyState inline variant="not-reported" />
            </Panel>
            <Panel>
              <PanelHeader title="Adherence concerns" />
              <EmptyState size="compact" title="Nothing flagged" description={"Today's triage flagged no adherence concerns."} />
            </Panel>
            <div className="lg:col-span-2">
              <ErrorState onRetry={() => undefined} />
            </div>
          </div>
        </Section>

        <Section title="Modal sizes" description={"sm · md · lg · xl — the body scrolls, header and footer stay"}>
          <Row label="Open">
            {(["sm", "md", "lg", "xl"] as const).map((size) => (
              <Button key={size} variant="secondary" onClick={() => setSized(size)}>
                {size.toUpperCase()}
              </Button>
            ))}
          </Row>
        </Section>

        <Section title="Choice cards" description={"A radio group shown as cards: for choices a reader compares side by side"}>
          <ChoiceCards
            label="Visit type"
            value={visit}
            onChange={setVisit}
            options={[
              { value: "clinic", label: "In clinic", description: "Physiotherapy room 3", icon: <Activity /> },
              { value: "home", label: "Home visit", description: "Patronage nurse", icon: <Users /> },
              { value: "video", label: "Video call", description: "Teleconsultation", icon: <CalendarDays />, disabled: true },
            ]}
          />
        </Section>

        <Section title="Selection controls">
          <div className="grid gap-6 md:grid-cols-3">
            <div className="grid">
              <Checkbox label="Morning exercises" defaultChecked />
              <Checkbox label="Evening walk" />
              <Checkbox label="Disabled, checked" disabled defaultChecked />
              <Checkbox label="With description" description="Sends a reminder 30 minutes before." />
            </div>
            <RadioGroup legend="Visit type">
              <Radio name="visit" label="In clinic" defaultChecked />
              <Radio name="visit" label="Home visit" />
              <Radio name="visit" label="Teleconsultation" />
              <Radio name="visit" label="Disabled" disabled />
            </RadioGroup>
            <div className="grid">
              <Switch label="SMS reminders" checked={sw} onChange={(e) => setSw(e.target.checked)} />
              <Switch label="Email digest" />
              <Switch label="Disabled" disabled defaultChecked />
            </div>
          </div>
          <Row label="Segmented control">
            <SegmentedControl label="View" value={seg} onChange={setSeg} options={[{ value: "list", label: "List" }, { value: "grid", label: "Grid" }]} className="w-56" />
          </Row>
        </Section>

        <Section title="Tabs">
          <Tabs label="Sections" value={tab} onValueChange={setTab} items={[{ value: "overview", label: "Overview" }, { value: "patients", label: "Patients", count: 24 }, { value: "reports", label: "Reports" }]} />
          <Tabs label="Period" variant="pill" value={pill} onValueChange={setPill} items={[{ value: "day", label: "Day" }, { value: "week", label: "Week" }, { value: "month", label: "Month" }]} className="max-w-sm" />
        </Section>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <MetricTile label="Assigned patients" value="128" icon={<Users />} delta={{ value: "12.4%", direction: "up" }} deltaTone="good" />
          <MetricTile label="Plans to review" value="7" icon={<FileText />} tone="violet" />
          <MetricTile label="High risk" value="3" icon={<Activity />} tone="danger" delta={{ value: "2", direction: "up" }} deltaTone="bad" />
          <MetricTile label="Open alerts" value="12" icon={<Bell />} tone="warning" />
        </div>

        <Section title="Badges">
          <Row label="Tones">
            <Badge>Neutral</Badge>
            <Badge tone="brand">Brand</Badge>
            <Badge tone="success" dot>Completed</Badge>
            <Badge tone="warning" dot>Pending</Badge>
            <Badge tone="danger" dot>Failed</Badge>
            <Badge tone="violet">Held</Badge>
            <Badge tone="outline">Outline</Badge>
          </Row>
        </Section>

        <Section title="Alerts" description="status × variant × size">
          <div className="grid gap-3">
            <Alert status="information">{t("uiKit.toastGuideline", "A new rehabilitation guideline is available in MyHub.")}</Alert>
            <Alert status="success">{t("uiKit.toastApproved", "Plan approved and sent to the patient.")}</Alert>
            <Alert status="warning">{t("uiKit.toastMissed", "Two sessions were missed this week.")}</Alert>
            <Alert status="error">{t("uiKit.toastNoResponse", "The monitoring service did not respond.")}</Alert>
            <Alert status="feature" size="xsmall">{t("uiKit.toastBeta", "Beta: AI-assisted plan drafting.")}</Alert>
            <Alert status="warning" variant="stroke" size="large" title="Part of this page could not be loaded." onDismiss={() => undefined} action={<Button variant="secondary" size="sm">Try again</Button>}>
              {t("uiKit.toastNotShown", "Not shown: triage counts. Nothing was estimated in its place.")}
            </Alert>
            <Alert status="error" variant="filled">{t("uiKit.toastCritical", "Critical: pain score 9/10 reported.")}</Alert>
            <Notice>{t("uiKit.inlineNotice", "Inline notice (shared Notice).")}</Notice>
          </div>
        </Section>

        <Section title="Table">
          <DataTable caption="Patients" tableId="kit" rows={ROWS} columns={columns} rowKey={(r) => r.id} empty={<EmptyState title="No patients" description="Nobody matches." />} />
          <Pagination page={page} totalPages={9} onPageChange={setPage} />
        </Section>

        <Section title="Overlays & feedback">
          <Row label="Open">
            <Button variant="primary" onClick={() => setModal(true)}>Open modal</Button>
            <Button variant="secondary" onClick={() => setDrawer(true)}>Open drawer</Button>
            <DropdownMenu trigger={<Button variant="secondary">Dropdown</Button>} align="start">
              <DropdownLabel>Patient</DropdownLabel>
              <DropdownItem icon={<FileText />}>Open chart</DropdownItem>
              <DropdownItem icon={<Download />}>Export PDF</DropdownItem>
              <DropdownSeparator />
              <DropdownItem icon={<Trash2 />} tone="danger">Remove</DropdownItem>
            </DropdownMenu>
            <Tooltip content="Tooltips only restate">
              <Button variant="ghost">{t("uiKit.hoverTooltip", "Hover for tooltip")}</Button>
            </Tooltip>
            <Button variant="secondary" onClick={() => notify({ title: "Plan approved", description: "Dilnoza Rahimova will see it on her next sign-in." })}>Toast: success</Button>
            <Button variant="secondary" onClick={() => notify({ title: "Could not save", description: "The server did not respond.", status: "error" })}>Toast: error</Button>
          </Row>
        </Section>

        <div className="grid gap-4 md:grid-cols-3">
          <EmptyState title="No visits today" description="Scheduled home visits will appear here." />
          <ErrorState onRetry={() => undefined} />
          <LoadingState label="Loading" rows={1} />
        </div>

        <Modal
          open={modal}
          onClose={() => setModal(false)}
          title="Approve rehabilitation plan"
          description="The patient receives the plan immediately."
          icon={<FileText />}
          footer={
            <>
              <Button variant="secondary" onClick={() => setModal(false)}>Cancel</Button>
              <Button variant="primary" onClick={() => setModal(false)}>Approve</Button>
            </>
          }
        >
          <Field label="Note to patient">{(p) => <Textarea placeholder="Optional" {...p} />}</Field>
        </Modal>
        <Modal
          open={sized !== null}
          onClose={() => setSized(null)}
          size={sized ?? "sm"}
          title="Refer to a specialist"
          description={"A Select and a searchable Select inside a modal: their lists open above it."}
          icon={<Users />}
          footer={
            <>
              <Button variant="secondary" onClick={() => setSized(null)}>Cancel</Button>
              <Button variant="primary" onClick={() => setSized(null)}>Send referral</Button>
            </>
          }
        >
          <div className="grid gap-4">
            <Field label="Specialty">{(p) => <Select {...p} searchable defaultValue="" placeholder="Choose a specialty" options={specialtyOptions} />}</Field>
            <Field label="Urgency">
              {(p) => (
                <Select {...p} defaultValue="routine">
                  <option value="routine">Routine</option>
                  <option value="soon">{"Within a week"}</option>
                  <option value="urgent">Urgent</option>
                </Select>
              )}
            </Field>
            <Field label="Reason">{(p) => <Textarea {...p} rows={8} placeholder="Clinical question for the specialist" />}</Field>
          </div>
        </Modal>
        <Drawer
          open={drawer}
          onClose={() => setDrawer(false)}
          title="Filters"
          description="Narrow the patient list."
          icon={<Filter />}
          footer={
            <>
              <Button variant="ghost" onClick={() => setDrawer(false)}>Reset</Button>
              <Button variant="primary" onClick={() => setDrawer(false)}>Apply</Button>
            </>
          }
        >
          <div className="grid gap-4">
            <Field label="Status">{(p) => <Select {...p}><option>Any</option><option>High risk</option></Select>}</Field>
            <Checkbox label="Only my patients" defaultChecked />
            <Checkbox label="Include discharged" />
          </div>
        </Drawer>
      </main>
    </ToastProvider>
  );
}
