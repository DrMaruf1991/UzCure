/** Workflow copy only; clinical text is always kept verbatim. */
export const PLAN_EDIT_RECOVERY_COPY = {
  en: {
    stale: 'This unsaved draft belongs to an earlier plan revision. The current section is shown below. Copy any text you need before discarding this draft; it cannot be saved over the current plan.',
    discard: 'Discard this unsaved draft',
    readback: 'The edit was accepted, but the current plan revision could not be confirmed. Editing and approval stay unavailable until the saved plan is read again.',
    retry: 'Read saved plan again',
    reading: 'Reading saved plan…',
    notSaved: 'The save could not be confirmed. Your draft remains open; check the explanation before trying again.',
    changedDeletion: 'This section changed after you chose an item to delete. Go back and review the current section before choosing again.',
  },
  ru: {
    stale: 'Этот несохранённый черновик относится к предыдущей редакции плана. Текущий раздел показан ниже. Скопируйте нужный текст перед удалением черновика: сохранить его поверх текущего плана нельзя.',
    discard: 'Удалить этот несохранённый черновик',
    readback: 'Изменение принято, но текущую редакцию плана подтвердить не удалось. Редактирование и утверждение недоступны, пока сохранённый план не будет прочитан повторно.',
    retry: 'Повторно прочитать сохранённый план',
    reading: 'Чтение сохранённого плана…',
    notSaved: 'Сохранение подтвердить не удалось. Черновик остаётся открытым; проверьте пояснение перед повторной попыткой.',
    changedDeletion: 'Раздел изменился после выбора элемента для удаления. Вернитесь и проверьте текущий раздел перед повторным выбором.',
  },
  uz: {
    stale: 'Bu saqlanmagan qoralama rejaning oldingi tahririga tegishli. Joriy boʻlim quyida koʻrsatilgan. Qoralamani oʻchirishdan oldin kerakli matnni nusxalang: uni joriy reja ustiga saqlab boʻlmaydi.',
    discard: 'Bu saqlanmagan qoralamani oʻchirish',
    readback: 'Oʻzgartirish qabul qilindi, ammo rejaning joriy tahririni tasdiqlab boʻlmadi. Saqlangan reja qayta oʻqilmaguncha tahrirlash va tasdiqlash mavjud emas.',
    retry: 'Saqlangan rejani qayta oʻqish',
    reading: 'Saqlangan reja oʻqilmoqda…',
    notSaved: 'Saqlashni tasdiqlab boʻlmadi. Qoralama ochiq qoladi; qayta urinishdan oldin izohni tekshiring.',
    changedDeletion: 'Oʻchiriladigan band tanlanganidan keyin bu boʻlim oʻzgardi. Orqaga qayting va qayta tanlashdan oldin joriy boʻlimni tekshiring.',
  },
  'uz-Cyrl': {
    stale: 'Бу сақланмаган қоралама режанинг олдинги таҳририга тегишли. Жорий бўлим қуйида кўрсатилган. Қораламани ўчиришдан олдин керакли матнни нусхаланг: уни жорий режа устига сақлаб бўлмайди.',
    discard: 'Бу сақланмаган қораламани ўчириш',
    readback: 'Ўзгартириш қабул қилинди, аммо режанинг жорий таҳририни тасдиқлаб бўлмади. Сақланган режа қайта ўқилмагунча таҳрирлаш ва тасдиқлаш мавжуд эмас.',
    retry: 'Сақланган режани қайта ўқиш',
    reading: 'Сақланган режа ўқилмоқда…',
    notSaved: 'Сақлашни тасдиқлаб бўлмади. Қоралама очиқ қолади; қайта уринишдан олдин изоҳни текширинг.',
    changedDeletion: 'Ўчириладиган банд танланганидан кейин бу бўлим ўзгарди. Орқага қайтинг ва қайта танлашдан олдин жорий бўлимни текширинг.',
  },
} as const;
