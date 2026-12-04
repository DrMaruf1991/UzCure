"use client";
import { useId } from 'react';
import { Select } from '@/components/uz/ui/select';
import { useLanguage } from '@/lib/i18n';

export type DoctorVideoRights = {
  licence_basis: 'clinic_owned' | 'creator_permission' | 'open_licence' | 'public_domain' | null;
  licence_reference: string;
  attribution: string;
  patient_display_permitted: boolean;
};
export const EMPTY_VIDEO_RIGHTS: DoctorVideoRights = {
  licence_basis: null, licence_reference: '', attribution: '', patient_display_permitted: false,
};
export const VIDEO_RIGHTS_COPY = {
  en: { title: 'Rights for this video', recorded: 'Use recorded source rights', clinic: 'Owned by the clinic', creator: 'Permission from the creator', open: 'Open licence', public: 'Public domain', reference: 'Licence or permission reference', attribution: 'Attribution', permitted: 'I have permission to store this video and show it to this patient.', note: 'Recorded source restrictions always apply. This statement does not approve the clinical exercise.', licence: 'Provide the licence basis and required permission reference.', display: 'Permission to store and show this video to the patient is required.', refused: 'Recorded source rights do not permit this use. Choose a permitted video.' },
  ru: { title: 'Права на это видео', recorded: 'Использовать зарегистрированные права источника', clinic: 'Принадлежит клинике', creator: 'Разрешение автора', open: 'Открытая лицензия', public: 'Общественное достояние', reference: 'Ссылка на лицензию или разрешение', attribution: 'Указание авторства', permitted: 'У меня есть разрешение хранить это видео и показывать его этому пациенту.', note: 'Ограничения зарегистрированного источника действуют всегда. Это заявление не утверждает клиническое упражнение.', licence: 'Укажите основание лицензии и необходимую ссылку на разрешение.', display: 'Требуется разрешение хранить видео и показывать его пациенту.', refused: 'Зарегистрированные права источника не разрешают такое использование. Выберите разрешённое видео.' },
  uz: { title: 'Ushbu videoga oid huquqlar', recorded: 'Qayd etilgan manba huquqlaridan foydalanish', clinic: 'Klinikaga tegishli', creator: 'Muallif ruxsati', open: 'Ochiq litsenziya', public: 'Jamoat mulki', reference: 'Litsenziya yoki ruxsat havolasi', attribution: 'Muallifni koʻrsatish', permitted: 'Ushbu videoni saqlash va shu bemorga koʻrsatish uchun ruxsatim bor.', note: 'Qayd etilgan manba cheklovlari doimo amal qiladi. Bu bayonot klinik mashqni tasdiqlamaydi.', licence: 'Litsenziya asosini va talab etilgan ruxsat havolasini kiriting.', display: 'Videoni saqlash va bemorga koʻrsatish uchun ruxsat talab etiladi.', refused: 'Qayd etilgan manba huquqlari bunday foydalanishga ruxsat bermaydi. Ruxsat etilgan videoni tanlang.' },
  'uz-Cyrl': { title: 'Ушбу видеога оид ҳуқуқлар', recorded: 'Қайд этилган манба ҳуқуқларидан фойдаланиш', clinic: 'Клиникага тегишли', creator: 'Муаллиф рухсати', open: 'Очиқ лицензия', public: 'Жамоат мулки', reference: 'Лицензия ёки рухсат ҳаволаси', attribution: 'Муаллифни кўрсатиш', permitted: 'Ушбу видеони сақлаш ва шу беморга кўрсатиш учун рухсатим бор.', note: 'Қайд этилган манба чекловлари доимо амал қилади. Бу баёнот клиник машқни тасдиқламайди.', licence: 'Лицензия асосини ва талаб этилган рухсат ҳаволасини киритинг.', display: 'Видеони сақлаш ва беморга кўрсатиш учун рухсат талаб этилади.', refused: 'Қайд этилган манба ҳуқуқлари бундай фойдаланишга рухсат бермайди. Рухсат этилган видеони танланг.' },
} as const;

/** Optional attestation supplies the existing server admission contract. No
 * source denial is overridden and no consent/rights checkbox is preselected. */
export function PlanVideoRights({ value, onChange, disabled }: {
  value: DoctorVideoRights; onChange: (value: DoctorVideoRights) => void; disabled: boolean;
}) {
  const { lang } = useLanguage();
  const copy = VIDEO_RIGHTS_COPY[lang];
  const id = useId();
  return <fieldset className="m-0 grid w-full min-w-0 gap-2 rounded-md border border-line p-3" data-media-rights="" disabled={disabled}>
    <legend className="px-1 text-label-sm">{copy.title}</legend>
    <Select aria-label={copy.title} value={value.licence_basis ?? ''} disabled={disabled} onChange={event => onChange({ ...value, licence_basis: (event.target.value || null) as DoctorVideoRights['licence_basis'] })}>
      <option value="">{copy.recorded}</option><option value="clinic_owned">{copy.clinic}</option><option value="creator_permission">{copy.creator}</option><option value="open_licence">{copy.open}</option><option value="public_domain">{copy.public}</option>
    </Select>
    {value.licence_basis ? <>
      <label className="grid gap-1 text-label-sm" htmlFor={`${id}-reference`}>{copy.reference}<input id={`${id}-reference`} maxLength={500} value={value.licence_reference} onChange={event => onChange({ ...value, licence_reference: event.target.value })} /></label>
      <label className="grid gap-1 text-label-sm" htmlFor={`${id}-attribution`}>{copy.attribution}<input id={`${id}-attribution`} maxLength={300} value={value.attribution} onChange={event => onChange({ ...value, attribution: event.target.value })} /></label>
      <label className="flex items-start gap-2 text-paragraph-sm"><input type="checkbox" className="mt-1" checked={value.patient_display_permitted} onChange={event => onChange({ ...value, patient_display_permitted: event.target.checked })} />{copy.permitted}</label>
    </> : null}
    <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.note}</p>
  </fieldset>;
}
