import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the rebuilt caregiver pages say that neither the corpus nor
 * community-care-copy.ts (shared with the nurse pages) already holds
 * (components/caregiver-*-gate.tsx, components/uz/care-alert-list.tsx).
 *
 * A caregiver is a relative, not a clinician: plain words, the action first,
 * and the assistance levels explained by what the helper actually did.
 */
export type CaregiverUiCopy = {
  /** StatCard hints on the overview. */
  peopleHint: string;
  exerciseHint: string;
  progressHint: string;
  /** The exercise detail on Patient plan. */
  dose: string;
  scheduledFor: string;
  howToHelp: string;
  noSafety: string;
  markedDone: string;
  /** What each assistance level means, in what the helper did. */
  assist: {
    independent: string;
    minimal: string;
    moderate: string;
    maximal: string;
    dependent: string;
  };
  /** Feed day groups and filters (reminders, red flags). */
  today: string;
  noDate: string;
  all: string;
  showLabel: string;
  unreadFilter: string;
  /** Progress card footer. */
  todaysExercises: string;
};

export const caregiverUiCopy: Record<LanguageCode, CaregiverUiCopy> = {
  en: {
    peopleHint: "Linked to your account by the patient",
    exerciseHint: "You can log their exercises",
    progressHint: "You can follow their progress",
    dose: "Dose",
    scheduledFor: "Scheduled for",
    howToHelp: "How to help",
    noSafety: "No safety limits were recorded for this exercise. If anything feels wrong, stop and contact the care team.",
    markedDone: "This exercise is marked done for today.",
    assist: {
      independent: "They did it on their own; you only watched.",
      minimal: "You helped a little; they did most of it.",
      moderate: "You did about half of the work.",
      maximal: "You did most of the work.",
      dependent: "You did all or nearly all of the work.",
    },
    today: "Today",
    noDate: "Date not recorded",
    all: "All",
    showLabel: "Show",
    unreadFilter: "Unread",
    todaysExercises: "Today's exercises",
  },
  uz: {
    peopleHint: "Hisobingizga bemorning oʻzi bogʻlagan",
    exerciseHint: "Mashqlarini qayd eta olasiz",
    progressHint: "Natijalarini kuzata olasiz",
    dose: "Dozalash",
    scheduledFor: "Rejalashtirilgan sana",
    howToHelp: "Qanday yordam berish kerak",
    noSafety: "Bu mashq uchun xavfsizlik chegaralari qayd etilmagan. Biror narsa notoʻgʻri tuyulsa, toʻxtating va parvarish jamoasiga murojaat qiling.",
    markedDone: "Bu mashq bugun uchun bajarilgan deb belgilangan.",
    assist: {
      independent: "Oʻzi bajardi; siz faqat kuzatib turdingiz.",
      minimal: "Biroz yordam berdingiz; asosiy qismini oʻzi bajardi.",
      moderate: "Ishning taxminan yarmini siz bajardingiz.",
      maximal: "Ishning koʻp qismini siz bajardingiz.",
      dependent: "Ishning hammasini yoki deyarli hammasini siz bajardingiz.",
    },
    today: "Bugun",
    noDate: "Sana qayd etilmagan",
    all: "Hammasi",
    showLabel: "Koʻrsatish",
    unreadFilter: "Oʻqilmagan",
    todaysExercises: "Bugungi mashqlar",
  },
  ru: {
    peopleHint: "Пациент сам связал их с вашим аккаунтом",
    exerciseHint: "Вы можете отмечать их упражнения",
    progressHint: "Вы можете следить за их прогрессом",
    dose: "Дозировка",
    scheduledFor: "Запланировано на",
    howToHelp: "Как помочь",
    noSafety: "Для этого упражнения не записаны ограничения безопасности. Если что-то кажется неправильным, остановитесь и свяжитесь с медицинской командой.",
    markedDone: "Это упражнение отмечено как выполненное сегодня.",
    assist: {
      independent: "Сделал сам; вы только наблюдали.",
      minimal: "Вы немного помогли; большую часть сделал сам.",
      moderate: "Вы сделали примерно половину работы.",
      maximal: "Вы сделали большую часть работы.",
      dependent: "Вы сделали всю или почти всю работу.",
    },
    today: "Сегодня",
    noDate: "Дата не записана",
    all: "Все",
    showLabel: "Показать",
    unreadFilter: "Непрочитанные",
    todaysExercises: "Упражнения на сегодня",
  },
  "uz-Cyrl": {
    peopleHint: "Ҳисобингизга беморнинг ўзи боғлаган",
    exerciseHint: "Машқларини қайд эта оласиз",
    progressHint: "Натижаларини кузата оласиз",
    dose: "Дозалаш",
    scheduledFor: "Режалаштирилган сана",
    howToHelp: "Қандай ёрдам бериш керак",
    noSafety: "Бу машқ учун хавфсизлик чегаралари қайд этилмаган. Бирор нарса нотўғри туюлса, тўхтатинг ва парвариш жамоасига мурожаат қилинг.",
    markedDone: "Бу машқ бугун учун бажарилган деб белгиланган.",
    assist: {
      independent: "Ўзи бажарди; сиз фақат кузатиб турдингиз.",
      minimal: "Бироз ёрдам бердингиз; асосий қисмини ўзи бажарди.",
      moderate: "Ишнинг тахминан ярмини сиз бажардингиз.",
      maximal: "Ишнинг кўп қисмини сиз бажардингиз.",
      dependent: "Ишнинг ҳаммасини ёки деярли ҳаммасини сиз бажардингиз.",
    },
    today: "Бугун",
    noDate: "Сана қайд этилмаган",
    all: "Ҳаммаси",
    showLabel: "Кўрсатиш",
    unreadFilter: "Ўқилмаган",
    todaysExercises: "Бугунги машқлар",
  },
};
