/**
 * What a clinic administrator should do about each refusal.
 *
 * The API answers an administrative action with a stable `error.code` and a
 * localised `error.message`. The message is written for whoever reads the log;
 * the code is the fact. Section 3.4 of the backend note of 11 September 2026
 * refuses five different ways and each one has a different remedy — accept the
 * invitation, approve the join request, ask the system administrator — so a
 * screen that renders "403" or even the server's own sentence leaves the
 * administrator holding a problem with no next step.
 *
 * It lives here rather than in one gate because the doctor screen and the
 * patient screen provoke the same refusals and were giving different answers
 * to them.
 */

type Translate = (key: string, fallback: string) => string;

export function clinicAdminErrorMessage(code: string | null, t: Translate): string {
  switch (code) {
    case "DOCTOR_NOT_FOUND":
      return t("cdErrDoctorNotFound", "This doctor is no longer in your clinic. Reload the list.");
    case "DOCTOR_INVITATION_NOT_ACCEPTED":
      return t("cdErrInvitationPending", "This doctor has not accepted your clinic's invitation yet. The action becomes available once they accept.");
    case "DOCTOR_JOIN_REQUEST_NOT_APPROVED":
      return t("cdErrJoinPending", "This doctor's join request is still open. Approve it on the Requests page first.");
    case "PASSWORD_RESET_NOT_ALLOWED":
      return t("cdErrResetNotAllowed", "This doctor also works at another clinic, so only the system administrator can reset their password.");
    case "DOCTOR_ACCOUNT_CHANGE_NOT_ALLOWED":
      return t("cdErrAccountChangeNotAllowed", "This doctor also works at another clinic, so only the system administrator can change their name, phone or status.");
    case "SPECIALTY_REVIEW_NOT_FOUND":
      return t("cdErrReviewNotFound", "Nothing is waiting for review on this doctor. Reload the list.");
    case "UNKNOWN_SPECIALTY":
      return t("cdErrUnknownSpecialty", "The platform does not accept that specialty. Choose one from the list.");
    case "CANNOT_ASSIGN_UNVERIFIED":
      return t("cdErrUnverified", "This doctor is not verified yet, so patients cannot be assigned to them.");
    case "VALIDATION_ERROR":
      return t("cdErrValidation", "Check the highlighted field and try again.");
    default:
      return t("cdErrGeneric", "The action could not be completed.");
  }
}
