import { ArrowRight } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { patientChartHref } from "@/lib/links";
import { Absent, ActionLink, Avatar, Badge, LinkButton } from "@/components/uz/primitives";
import { EmptyState } from "@/components/uz/states";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { WB_TH } from "@/components/uz/doctor-wb";
import type { TodayCopy } from "./copy";
import { TODAY_TABLE_ROW } from "./queue-section";

export type RosterRow = { patient_id: number; name?: string | null; diagnosis?: string | null; assignment_role?: string | null };

export const ASSIGNED_TITLE_ID = "doctor-today-assigned-title";

/** The directory link in the card header; the skeleton renders the same one. */
export function DirectoryLink({ label }: { label: string }) {
  return (
    <LinkButton href="/dashboard/patients" size="sm" variant="secondary">
      {label}
      <ArrowRight aria-hidden="true" className="size-4" />
    </LinkButton>
  );
}

/**
 * §5.2 Assigned Patients Snapshot.
 *
 * The full column set DD-5.2 asks for — Rehab status, Attention state, Last
 * meaningful event, Next action, Care team — has no backing field on
 * `GET /doctor-patient/my` (`PatientSummary` in doctor_patient.py carries only
 * patient_id, name, diagnosis, assignment_role, assigned_at). Rendering those
 * columns anyway would mean inventing per-patient clinical state in the
 * browser, which the mandate forbids outright. Only the columns the server
 * actually returns are rendered; `columnsNote` says plainly what is still
 * missing, so the gap reads as "not shipped yet" and never as "no events".
 *
 * Sort order is left exactly as the server returns it (newest assignment
 * first — DD-2's own named problem with the current live page) rather than
 * re-ranked by an invented urgency score; `sortNote` says so. Re-ranking
 * belongs to the backend the day it exposes an actionability field here, the
 * same way Needs Attention Now and Review Today already do.
 */
export function AssignedPatientsSection({ copy, rows }: { copy: TodayCopy; rows: RosterRow[] }) {
  const { t } = useLanguage();
  return (
    <WbCard aria-labelledby={ASSIGNED_TITLE_ID}>
      <WbHeader
        title={copy.assignedPatients.title}
        titleId={ASSIGNED_TITLE_ID}
        description={copy.assignedPatients.description}
        actions={<DirectoryLink label={copy.assignedPatients.directory} />}
      />
      {rows.length === 0 ? (
        <WbBody flush>
          <EmptyState size="inline" title={copy.assignedPatients.empty} />
        </WbBody>
      ) : (
        <>
          <WbBody flush>
            <Table aria-labelledby={ASSIGNED_TITLE_ID} caption={copy.assignedPatients.title} stack>
              <thead>
                <tr>
                  <Th className={WB_TH}>{copy.patient}</Th>
                  <Th className={WB_TH}>{copy.assignedPatients.condition}</Th>
                  <Th className={WB_TH}>{copy.assignedPatients.assignment}</Th>
                  <Th className={WB_TH}><span className="sr-only">{copy.assignedPatients.open}</span></Th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <Tr key={row.patient_id} className={TODAY_TABLE_ROW}>
                    <Td data-lead="">
                      <span className="flex min-w-0 items-center gap-3">
                        <Avatar name={row.name ?? copy.unknownPatient(row.patient_id)} className="size-8" />
                        <span className="grid min-w-0 gap-0.5">
                          <span className="truncate text-label-sm text-foreground">{row.name ?? copy.unknownPatient(row.patient_id)}</span>
                          <span className="tabular text-paragraph-xs text-muted-foreground">ID {row.patient_id}</span>
                        </span>
                      </span>
                    </Td>
                    <Td data-label={copy.assignedPatients.condition} className="text-paragraph-sm text-muted-foreground">
                      {row.diagnosis ?? <Absent label={copy.notRecorded} />}
                    </Td>
                    <Td data-label={copy.assignedPatients.assignment}>
                      {row.assignment_role ? <Badge tone="brand">{t(`p360Role_${row.assignment_role}`, row.assignment_role.replaceAll("_", " "))}</Badge> : null}
                    </Td>
                    <Td align="end" data-label={copy.assignedPatients.open}>
                      <ActionLink data-row-action="" href={patientChartHref(row.patient_id)}>
                        {copy.openChart}
                        <ArrowRight aria-hidden="true" className="size-4" />
                      </ActionLink>
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </WbBody>
          <AssignedFooter notes={[copy.assignedPatients.sortNote, copy.assignedPatients.columnsNote]} />
        </>
      )}
    </WbCard>
  );
}

/** Static copy known before the fetch, so the skeleton renders it for real. */
export function AssignedFooter({ notes }: { notes: string[] }) {
  return (
    <WbFooter className="grid gap-1">
      {notes.map((note) => (
        <p key={note} className="m-0 text-paragraph-xs text-muted-foreground">
          {note}
        </p>
      ))}
    </WbFooter>
  );
}
