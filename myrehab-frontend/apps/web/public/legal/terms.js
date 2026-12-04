(function () {
  var TITLES = {
    uz: ["Foydalanish shartlari", "UzCure mobil ilovasidan foydalanish qoidalari"],
    ru: ["Условия использования", "Правила использования мобильного приложения UzCure"],
    en: ["Terms of Service", "Rules for using the UzCure mobile app"]
  };
  var buttons = document.querySelectorAll("nav.langs button");
  var title = document.getElementById("pageTitle");
  var sub = document.getElementById("pageSub");

  function show(lang) {
    ["uz", "ru", "en"].forEach(function (code) {
      document.getElementById(code).hidden = code !== lang;
    });
    buttons.forEach(function (b) {
      b.setAttribute("aria-selected", String(b.dataset.lang === lang));
    });
    title.textContent = TITLES[lang][0];
    sub.textContent = TITLES[lang][1];
    document.documentElement.lang = lang;
    document.title = TITLES[lang][0] + " — UzCure";
    try { location.hash = lang; } catch {}
  }

  buttons.forEach(function (b) {
    b.addEventListener("click", function () { show(b.dataset.lang); });
  });

  var initial = (location.hash || "").replace("#", "");
  if (["uz", "ru", "en"].indexOf(initial) !== -1) show(initial);
})();
