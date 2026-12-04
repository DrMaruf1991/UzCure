/* Why the decision panel is shut, in the four delivered languages.
 *
 * These sentences are clinical statements about a job's state, so a
 * status-to-copy mis-mapping is a false statement on screen rather than a
 * cosmetic slip — an approved plan can be made to say it was rejected with a
 * clinical reason. They live here, outside the review gate's own COPY table,
 * because the guard for that is `e2e/plan-screen-structure.spec.ts` asserting
 * the exact sentence each status must produce, and it cannot import the gate
 * component. Its previous assertion was "longer than twenty characters and not
 * the open-decision note", which all six of these satisfy.
 *
 * `approvedDeliverable` and `approvedNoControl` are two sentences for one
 * status because the Deliver control is not always on the screen. It renders
 * from `approval`, which is recovered by a SECOND call — GET
 * /plans/jobs?status=approved, the only endpoint carrying plan_id — and that
 * call is allowed to fail silently so a failed lookup does not block the whole
 * review. Measured on the running dev server with the lookup fulfilled 500:
 * the note read "Delivery is the remaining step" while the Deliver button was
 * absent and nothing said anything had failed. A screen must not name a step it
 * does not offer.
 *
 * Rejection rationale is optional in RejectRequestDTO and is not a field in
 * the public JobRecord. A rejected status certifies closure, not a clinical
 * reason; the generic sentence must not assert one.
 *
 * THERE IS NO SENTENCE FOR `needs_clinician_input`, and the branch that used to
 * produce one was unreachable. doctor-plan-review-gate.tsx:535 returns the
 * reconciliation screen for that status before the decision panel is computed
 * at all — there is no plan document, no panel and no halves to explain. Found
 * by writing the test: all four language runs of that case timed out waiting
 * for `.plan-doc`. A status whose sentence can never render is not copy, it is
 * a claim that the panel handles a case it never sees; the test that replaces
 * it asserts the early return instead.
 */
export const PLAN_DECISION_CLOSED_COPY = {
  en: {
    half: 'Not available',
    approving: 'This plan is being approved. No decision is open here until the server records it.',
    approvedDeliverable:
      'This plan was approved, so it can no longer be approved or rejected here. Delivery is the remaining step.',
    approvedDelivered: 'This plan was approved and delivered to the patient on {when}. The workflow here is complete.',
    approvedNoControl:
      'This plan was approved, so it can no longer be approved or rejected here. Its delivery record could not be read, so delivery cannot be started from this screen.',
    rejected: 'This plan was rejected and closed, so no decision is open here.',
    other: 'This job is not open for a decision in its current state.'
  },
  uz: {
    half: 'Mavjud emas',
    approving: 'Bu reja tasdiqlanmoqda. Server uni yozib olgunicha bu yerda qaror ochiq emas.',
    approvedDeliverable:
      'Bu reja tasdiqlangan, shuning uchun uni bu yerda tasdiqlash yoki rad etish mumkin emas. Qolgan qadam — yetkazish.',
    approvedDelivered: 'Reja tasdiqlandi va {when} bemorga yetkazildi. Bu yerdagi jarayon yakunlangan.',
    approvedNoControl:
      'Bu reja tasdiqlangan, shuning uchun uni bu yerda tasdiqlash yoki rad etish mumkin emas. Yetkazish yozuvini oʻqib boʻlmadi, shuning uchun yetkazishni bu ekrandan boshlab boʻlmaydi.',
    rejected:
      'Bu reja rad etilgan va yopilgan, shuning uchun bu yerda qaror ochiq emas.',
    other: 'Bu ish hozirgi holatida qaror uchun ochiq emas.'
  },
  ru: {
    half: 'Недоступно',
    approving: 'План утверждается. До записи на сервере здесь решение недоступно.',
    approvedDeliverable:
      'План уже утверждён, поэтому здесь его нельзя ни утвердить, ни отклонить. Остаётся передача.',
    approvedDelivered: 'План утверждён и доставлен пациенту {when}. Здесь процесс завершён.',
    approvedNoControl:
      'План уже утверждён, поэтому здесь его нельзя ни утвердить, ни отклонить. Запись о передаче прочитать не удалось, поэтому начать передачу с этого экрана нельзя.',
    rejected:
      'План отклонён и закрыт, поэтому здесь решение недоступно.',
    other: 'В текущем состоянии по этой задаче решение недоступно.'
  },
  'uz-Cyrl': {
    half: 'Мавжуд эмас',
    approving: 'Бу режа тасдиқланмоқда. Сервер уни ёзиб олгунича бу ерда қарор очиқ эмас.',
    approvedDeliverable:
      'Бу режа тасдиқланган, шунинг учун уни бу ерда тасдиқлаш ёки рад этиш мумкин эмас. Қолган қадам — етказиш.',
    approvedDelivered: 'Режа тасдиқланди ва {when} беморга етказилди. Бу ердаги жараён якунланган.',
    approvedNoControl:
      'Бу режа тасдиқланган, шунинг учун уни бу ерда тасдиқлаш ёки рад этиш мумкин эмас. Етказиш ёзувини ўқиб бўлмади, шунинг учун етказишни бу экрандан бошлаб бўлмайди.',
    rejected:
      'Бу режа рад этилган ва ёпилган, шунинг учун бу ерда қарор очиқ эмас.',
    other: 'Бу иш ҳозирги ҳолатида қарор учун очиқ эмас.'
  }
} as const;
