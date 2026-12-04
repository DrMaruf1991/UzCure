"""A. 4-language & Uzbek-script deep audit over 100% of active rows (read-only)."""
import re, json, collections as C, sys
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.stdout.reconfigure(encoding="utf-8")
OUT = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch\ml_results.json"

rows = load(IN_ROWS)
media = load(IN_MEDIA)
OWN = {a["exercise_id"] for a in media}
A = [r for r in rows if r["is_active"] is True]
assert len(A) == 10221, len(A)
STATUS = lambda r: "offerable" if offerable(r) else "pending_review"
FPF = ("display_name", "instructions")  # fingerprinted fields (G01 contract)

APO = "ʻʼ'’‘`´"
CYR = "\u0400-\u04FF"
RX = {
    "uzc_yo_apostrophe": re.compile(f"[ёЁ][{APO}]"),
    "uzc_g_apostrophe": re.compile(f"[гГ][{APO}]"),
    "uzc_o_apostrophe": re.compile(f"[оО][{APO}]"),
    "uzc_degree_ts": re.compile(r"°\s*[ЦC]?Ц|\d\s*°?\s*Ц(?![\u0400-\u04FF])"),
    "uzc_mixed_script_token": re.compile(r"(?=\w*[A-Za-z])(?=\w*[\u0400-\u04FF])\w+"),
    "uzc_russian_only_letter": re.compile(r"\w*[ыщЫЩ]\w*"),
}
STRAY = re.compile(f"(?<=[{CYR}])[{APO}](?=[{CYR}])|[ʻʼ](?=[{CYR}])|(?<=[{CYR}])[ʻʼ]")
MOJ = re.compile(r"Ã[\x80-\xbf]|Â[\x80-\xbf]|â€|Ð[\x80-\xbf]|Ñ[\x80-\xbf]|Ò[\x80-\xbf]|\ufffd"
                 r"|(?:[РС][ЂЃ‚ѓ„…†‡€‰Љ‹ЊЌЋЏђ‘’“”•–—™љ›њќћџЎўЈ¤Ґ¦§©Є¬®Ї°±Ііґµ¶·№єјЅѕї»]){2,}"
                 r"|\?{3,}|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[\u200b-\u200f\u2060\ufeff]")
PLACEHOLDER = re.compile(r"\{\{|\}\}|\bTODO\b|\bTBD\b|lorem ipsum|translation missing|\[(?:ru|uz|en|uz-Cyrl|uz-Latn)\]", re.I)
RU_FUNC = re.compile(r"(?<![\w])(для|при|или|что|это|если|после|перед|только|также|как|на|не|по|в|и|с)(?![\w])", re.I)
UZ_SPECIFIC = re.compile(r"[ўқғҳЎҚҒҲ]")
UZL_OKINA_NONCANON = re.compile(r"(?<=[oOgG])[’‘'`´]")
CYR_CH = re.compile(f"[{CYR}]")
LAT_WORD = re.compile(r"(?<![A-Za-z0-9ʻʼ'’])[A-Za-z][A-Za-z'’\-]*(?![A-Za-z0-9])")

# ---------- lexicons built from the dump itself (deterministic) ----------
en_low, uzl_low, en_any = C.Counter(), C.Counter(), C.Counter()
for r in A:
    for sc, f, lg, t in units(r):
        if not isinstance(t, str):
            continue
        if lg == "en":
            for w in LAT_WORD.findall(t):
                en_any[w.lower()] += 1
                if w.islower():
                    en_low[w] += 1
        elif lg == "uz-Latn":
            for w in re.findall(r"[A-Za-zʻʼ]+", t):
                if w.islower():
                    uzl_low[w] += 1
UNIT_OK = {"x", "s", "cm", "min", "m", "bpm", "kg", "sm", "mm", "rpm", "ml", "mmol", "sec", "spm", "km", "h", "ms", "l",
           "hz", "et", "al", "mmhg", "kcal", "g", "mg", "rm", "kpa", "cmh", "lpm", "w", "kj", "mcg", "iu", "dl", "mv"}
PHONEME_OK = {"pa", "ta", "ka", "p", "b", "t", "k", "ah", "oo", "u", "a", "p-b", "t-d", "k-g", "pa-ta-ka", "sp", "st", "tr",
              "m-", "c-a-d-g-o", "ee", "o", "i", "e", "sh", "ch", "s-sh"}
LATIN_MED_OK = {"bifida", "hallux", "valgus", "rigidus", "patella", "spina", "occulta", "varus", "equinovarus", "in", "situ",
                "vivo", "vitro", "per", "os"}
CITATION_TAIL = re.compile(r"^\s*(?:et al\.?|\d{4}|[,;]?\s*\d{4})")


def common_en(w):
    return en_low.get(w.lower(), 0) >= 20


def classify_latin(t, lg):
    """Return list of (kind, run_text) for untranslated English / Uzbek-Latin material in a ru/uz-Cyrl string."""
    toks = [(m.start(), m.end(), m.group(0)) for m in LAT_WORD.finditer(t)]
    flags = []
    for s, e, w in toks:
        wl = w.lower().strip("-'’")
        kind = None
        if len(wl) <= 1:
            kind = None
        elif lg == "uz-Cyrl" and len(wl) >= 3 and uzl_low.get(wl, 0) >= 5 and en_any.get(wl, 0) == 0:
            kind = "UZL"
        elif w.islower():
            if wl not in UNIT_OK and wl not in PHONEME_OK and wl not in LATIN_MED_OK:
                kind = "EN"
        elif w[0].isupper() and (len(w) == 1 or w[1:].islower()):
            if common_en(w) and not CITATION_TAIL.match(t[e:e + 8]):
                kind = "EN"
        flags.append((s, e, w, kind))
    out, cur = [], []
    def flush():
        if cur:
            k = "UZL" if any(x[3] == "UZL" for x in cur) else "EN"
            out.append((k, t[cur[0][0]:cur[-1][1]], len(cur)))
    for i, x in enumerate(flags):
        if x[3] and cur and re.fullmatch(r"[\s\-/,&+]*", t[cur[-1][1]:x[0]]) and cur[-1][3] and (x[3] == cur[-1][3] or True):
            cur.append(x)
        elif x[3]:
            flush(); cur = [x]
        else:
            flush(); cur = []
    flush()
    return out


EN_STRICT_FUNC = {"the", "and", "with", "your", "of", "to", "for", "while", "from", "into", "until", "each", "then", "or",
                  "is", "are", "keep", "slowly", "hold", "you", "on", "at", "in", "as", "by", "after", "before", "not", "do"}
DOSE_EN = {"sets", "session", "sessions", "bouts", "bout", "cycles", "rounds", "intervals", "trials", "blocks", "passes",
           "circuits", "walks", "holds", "reps", "daily", "weekly", "day", "multiple", "supervised", "flights", "breaks",
           "supersets", "week", "times", "per"}


def uzl_english(t):
    out = []
    ws = list(re.finditer(r"[A-Za-zʻʼ'’\-]+", t))
    run = []
    def flush():
        if len(run) >= 3:
            words = [m.group(0).lower() for m in run]
            if any(w in EN_STRICT_FUNC for w in words) and sum(common_en(w) for w in words) >= 0.8 * len(words):
                out.append(("prose", t[run[0].start():run[-1].end()]))
    for m in ws:
        w = m.group(0).lower()
        if common_en(w) and "ʻ" not in w and "ʼ" not in w and (not run or re.fullmatch(r"[\s,]*", t[run[-1].end():m.start()])):
            run.append(m)
        else:
            flush(); run.clear()
            if common_en(w) and "ʻ" not in w and "ʼ" not in w:
                run.append(m)
    flush()
    for m in ws:
        if m.group(0) in DOSE_EN:
            out.append(("dose_term", m.group(0)))
    return out


EN_NEG = re.compile(r"\b(?:not|no|never|avoid\w*|stop|stops|stopping|without|don'?t|cannot|can'?t|contraindicat\w*|discontinu\w*|cease|prohibit\w*|do\s+not)\b(?!-)", re.I)
EN_NEG_STRICT = re.compile(r"\b(?:do\s+not|don'?t|never|must\s+not|avoid\w*|stop(?:\s+(?:immediately|if|the|exercis\w*|when))|contraindicat\w*|discontinu\w*)\b", re.I)
RU_NEG = re.compile(r"(?<![а-яё])(?:не|нет|ни|нельзя|без|безо|никогда|избега\w*|избеж\w*|прекрат\w*|прекращ\w*|останов\w*|запрещ\w*|запрет\w*|противопоказ\w*|недопуст\w*|исключ\w*|воздерж\w*|отказ\w*|отмен\w*|приостанов\w*|стоп|не(?!медлен|скольк|обходим|дел|йро|рв|кот|сущ|бол|мног|прерыв|подвиж|посредств|зависим)\w+)(?![а-яё])", re.I)
UZL_NEG = re.compile(r"\w*(?:mang|mangiz|masdan|maslik|masligi|masin|may|magan|maydi|mas|maydigan|mas?ligini)\b|emas\b|yoʻq|taqiq|toʻxtat|saqlan|qochin|qoching|\w+siz\b|chekla|man\s+etil|ruxsat\s+etilma|saqla|oldini\s+ol", re.I)
UZC_NEG = re.compile(r"\w*(?:манг|мангиз|масдан|маслик|маслиги|масин|май|маган|майди|мас|майдиган|маслигини)(?![\w])|эмас(?![\w])|йўқ|тақиқ|тўхтат|сақлан|қочин|қочинг|\w+сиз(?![\w])|чекла|ман\s+этил|рухсат\s+этилма|сақла|олдини\s+ол", re.I)
SAFETY_FIELDS = re.compile(r"safety\.localized|breathing_and_tempo|compensatory_avoidance|\.execution$|^instructions\.")


def ctx(t, m, w=30):
    return t[max(0, m.start() - w):m.end() + w]


D = {"uz_cyrl_defects": [], "uz_latn_defects": [], "ru_defects": [], "en_defects": []}
def add(bucket, r, fpath, scope, cat, sev, evidence, fix=None, extra=None):
    d = {"exercise_id": r["exercise_id"], "status": STATUS(r), "owner_verified_video": r["exercise_id"] in OWN,
         "fingerprint_locked_field": fpath.split(".")[0] in FPF and r["exercise_id"] in OWN,
         "field": fpath, "scope": scope, "category": cat, "severity": sev, "evidence": evidence}
    if fix is not None:
        d["proposed_fix"] = fix
    if extra:
        d.update(extra)
    D[bucket].append(d)


def uzc_fix(t):
    t2 = re.sub(f"ё[{APO}]", "йў", t); t2 = re.sub(f"Ё[{APO}]", "Йў", t2)
    t2 = re.sub(f"г[{APO}]", "ғ", t2); t2 = re.sub(f"Г[{APO}]", "Ғ", t2)
    t2 = re.sub(f"о[{APO}]", "ў", t2); t2 = re.sub(f"О[{APO}]", "Ў", t2)
    t2 = re.sub(r"°\s*Ц", "°C", t2)
    return t2

fix_sim = {"units_fixed": 0, "residual_after_fix": 0}
LP_FREQ = C.Counter(((cp(r).get("progression_regression") or {}).get("localized_progression") or {}).get("en") or "" for r in A)
for r in A:
    U = list(units(r))
    by = C.defaultdict(dict)
    for sc, f, lg, t in U:
        key = re.sub(r"\.(en|ru|uz|uz-Latn|uz-Cyrl)(?=\.|\[|$)", ".{L}", f, count=1)
        by[key][lg if not f.startswith(("display_name.uz", "instructions.uz")) or not f.endswith(".uz") else "uz"] = (f, sc, t)
    for sc, f, lg, t in U:
        if t is None or (isinstance(t, str) and not t.strip()):
            bucket = {"uz-Cyrl": "uz_cyrl_defects", "uz-Latn": "uz_latn_defects", "ru": "ru_defects"}.get(lg, "en_defects")
            add(bucket, r, f, sc, "empty_or_null", "high", repr(t))
            continue
        if not isinstance(t, str):
            continue
        bucket = {"uz-Cyrl": "uz_cyrl_defects", "uz-Latn": "uz_latn_defects", "ru": "ru_defects"}.get(lg, "en_defects")
        for m in MOJ.finditer(t):
            add(bucket, r, f, sc, "mojibake_or_control_char", "high", repr(ctx(t, m)))
        for m in PLACEHOLDER.finditer(t):
            add(bucket, r, f, sc, "placeholder_token", "high", ctx(t, m))
        if lg == "uz-Cyrl":
            hit = False
            for cat in ("uzc_yo_apostrophe", "uzc_g_apostrophe", "uzc_o_apostrophe", "uzc_degree_ts"):
                for m in RX[cat].finditer(t):
                    hit = True
                    add(bucket, r, f, sc, cat, "high", ctx(t, m), fix={"from": m.group(0), "to": uzc_fix(m.group(0))})
            for m in STRAY.finditer(t):
                if t[m.start() - 1:m.start()] in "ёЁгГоО":
                    continue
                add(bucket, r, f, sc, "uzc_stray_apostrophe_in_cyrillic_word", "high", ctx(t, m))
            for m in RX["uzc_mixed_script_token"].finditer(t):
                tok = m.group(0)
                lat = re.match(r"^[A-Za-z0-9]+(?=[\u0400-\u04FF])", tok)
                minor = bool(lat) and re.fullmatch(r"[A-Z0-9]{2,}", lat.group(0) or "") is not None
                add(bucket, r, f, sc, "uzc_latin_suffix_glued_to_abbreviation" if minor else "uzc_mixed_script_token",
                    "low" if minor else "high", ctx(t, m))
            for m in RX["uzc_russian_only_letter"].finditer(t):
                add(bucket, r, f, sc, "uzc_russian_only_letter", "medium", ctx(t, m))
            rf = [m for m in RU_FUNC.finditer(t)
                  if (len(m.group(0)) >= 2 and m.group(0).islower()
                      and re.search(f"[{CYR}]{{2,}}\\s$", t[:m.start()]) and re.match(f"\\s[{CYR}]{{2,}}", t[m.end():]))
                  or (m.group(0) == "и" and re.search(f"[{CYR}]{{3,}}\\s$", t[:m.start()]) and re.match(f"\\s[{CYR}]{{3,}}", t[m.end():]))]
            if rf:
                add(bucket, r, f, sc, "uzc_russian_function_word", "high" if len(rf) >= 2 else "medium",
                    "; ".join(ctx(t, m, 20) for m in rf[:3]), extra={"hits": len(rf)})
            ru_t = by[re.sub(r"\.(uz-Cyrl)(?=\.|\[|$)", ".{L}", f, count=1)].get("ru")
            if ru_t and isinstance(ru_t[2], str) and ru_t[2].strip() == t.strip() and len(re.findall(f"[{CYR}]+", t)) >= 4:
                add(bucket, r, f, sc, "uzc_identical_to_ru", "high", t[:120])
            for kind, run, n in classify_latin(t, lg):
                if kind == "UZL":
                    add(bucket, r, f, sc, "uzc_untransliterated_uzbek_latin", "high", run)
                else:
                    add(bucket, r, f, sc, "uzc_untranslated_english_prose" if n >= 3 else "uzc_untranslated_english_term",
                        "high" if n >= 3 else "medium", run)
            if hit:
                fix_sim["units_fixed"] += 1
                t2 = uzc_fix(t)
                if any(RX[c].search(t2) for c in ("uzc_yo_apostrophe", "uzc_g_apostrophe", "uzc_o_apostrophe", "uzc_degree_ts")) or STRAY.search(t2):
                    fix_sim["residual_after_fix"] += 1
        elif lg == "uz-Latn":
            for m in CYR_CH.finditer(t):
                add(bucket, r, f, sc, "uzl_cyrillic_bleed", "high", ctx(t, m))
            for m in UZL_OKINA_NONCANON.finditer(t):
                add(bucket, r, f, sc, "uzl_noncanonical_okina", "low", ctx(t, m))
            en_t = by[re.sub(r"\.(uz-Latn|uz)(?=\.|\[|$)", ".{L}", f, count=1)].get("en")
            if en_t and isinstance(en_t[2], str) and en_t[2].strip() == t.strip() and len(re.findall(r"[A-Za-z]+", t)) >= 3:
                add(bucket, r, f, sc, "uzl_identical_to_en", "high", t[:120])
            for kind, run in uzl_english(t):
                add(bucket, r, f, sc, "uzl_untranslated_english_prose" if kind == "prose" else "uzl_untranslated_english_dose_term",
                    "high" if kind == "prose" else "medium", run)
        elif lg == "ru":
            for m in re.finditer(r"\w*[ўқғҳЎҚҒҲ]\w*", t):
                add(bucket, r, f, sc, "ru_uzbek_letter_bleed", "high", ctx(t, m))
            for m in re.finditer(r"[ʻʼ]", t):
                add(bucket, r, f, sc, "ru_uzbek_okina_bleed", "high", ctx(t, m))
            for kind, run, n in classify_latin(t, lg):
                add(bucket, r, f, sc, "ru_untranslated_english_prose" if n >= 3 else "ru_untranslated_english_term",
                    "high" if n >= 3 else "medium", run)
            en_t = by[re.sub(r"\.(ru)(?=\.|\[|$)", ".{L}", f, count=1)].get("en")
            en_s = en_t[2] if en_t and isinstance(en_t[2], str) else ""
            if en_s:
                if en_s.strip() == t.strip() and len(re.findall(r"[A-Za-z]+", t)) >= 3:
                    add(bucket, r, f, sc, "ru_identical_to_en", "high", t[:120])
                if len(en_s) >= 80 and len(t) / len(en_s) < 0.35:
                    add(bucket, r, f, sc, "ru_truncation_suspect_length_ratio", "medium",
                        f"len_ru={len(t)} len_en={len(en_s)} ru_tail={t[-60:]!r}")
                if t.rstrip().endswith(("...", "…")) and not en_s.rstrip().endswith(("...", "…")):
                    add(bucket, r, f, sc, "ru_truncation_ellipsis", "medium", t[-80:])
                LM = re.compile(r"(?:(?<=^)|(?<=[\s;:.,]))\d{1,2}\)(?=\s)")
                tt, ee = LM.sub("", t), LM.sub("", en_s)
                for o, c in (("«", "»"), ("(", ")")):
                    ti = tt.count(o) - tt.count(c)
                    ei = (ee.count("(") - ee.count(")")) if o == "(" else 0
                    if ti != ei:
                        add(bucket, r, f, sc, "ru_unbalanced_brackets_or_quotes", "medium", f"ru_imbalance{o}{c}={ti} en_imbalance={ei}: {t[-100:]}")
                if SAFETY_FIELDS.search(f) and EN_NEG.search(en_s) and not RU_NEG.search(t):
                    strict = EN_NEG_STRICT.search(en_s)
                    add(bucket, r, f, sc, "ru_safety_polarity_dropped" if strict else "ru_negation_absent_weak_cue",
                        "high" if strict else "low",
                        f"EN={en_s[:200]!r} | RU={t[:200]!r}", extra={"en_negation": (strict or EN_NEG.search(en_s)).group(0), "cue_type": ("stop_clause" if strict and re.match(r"stop", strict.group(0), re.I) else "prohibition") if strict else "weak"})
        if lg in ("uz-Cyrl", "uz-Latn"):
            en_t = by[re.sub(r"\.(uz-Latn|uz-Cyrl|uz)(?=\.|\[|$)", ".{L}", f, count=1)].get("en")
            en_s = en_t[2] if en_t and isinstance(en_t[2], str) else ""
            NEG = UZC_NEG if lg == "uz-Cyrl" else UZL_NEG
            if en_s and SAFETY_FIELDS.search(f) and EN_NEG_STRICT.search(en_s) and not NEG.search(t):
                add(bucket, r, f, sc, ("uzc" if lg == "uz-Cyrl" else "uzl") + "_safety_polarity_dropped", "high",
                    f"EN={en_s[:200]!r} | {lg}={t[:200]!r}", extra={"en_negation": EN_NEG_STRICT.search(en_s).group(0), "cue_type": "stop_clause" if re.match(r"stop", EN_NEG_STRICT.search(en_s).group(0), re.I) else "prohibition"})
        if f.startswith("clinical_profile.fitt_vp.dosage_descriptions.") and lg in ("ru", "uz-Cyrl", "uz-Latn"):
            pat = {"ru": r"Частота:\s*([^;]*);", "uz-Cyrl": r"Частота:\s*([^;]*);", "uz-Latn": r"Chastota:\s*([^;]*);"}[lg]
            m = re.search(pat, t)
            src = (r.get("dosage_ranges") or {}).get("frequency") or r.get("default_frequency") or ""
            if m:
                fr = m.group(1)
                if re.search(r"\d\s*/\s|\(\s*-\s*\)|\(\s*/?\s*\)|_|\s/\s|\(\s*\d*\s*/\s*\)|-\s+\+|\s{2,}", fr):
                    add(bucket, r, f, "ext", "dosage_description_garbled_frequency", "high", f"src={src!r} -> {fr!r}")
                nums = re.findall(r"\d+(?:-\d+)?", fr)
                srcl = src.lower()
                perday = re.search(r"\d+(?:-\d+)?\s*(?:x|times)\s*(?:/|per\s*|a\s*)?\s*(?:day|daily)\b|\b(?:once|twice)\s+daily", srcl)
                weekword = re.search(r"раз/нед|ҳафтасига|haftasiga", fr)
                if perday and weekword and not re.search(r"(?:x|times|days?)\s*/?\s*(?:week|wk)", srcl):
                    add(bucket, r, f, "ext", "dosage_description_per_day_rendered_as_per_week", "high", f"src={src!r} -> {fr!r}")
                elif re.match(r"^\s*daily\b", srcl) and re.search(r"3-5", fr) and weekword and "3-5" not in srcl:
                    add(bucket, r, f, "ext", "dosage_description_daily_rendered_as_3_5_per_week", "high", f"src={src!r} -> {fr!r}")
            hm = re.search({"ru": r"\(удержание\s*([^)]*)\)", "uz-Cyrl": r"\(ушлаб туриш\s*([^)]*)\)", "uz-Latn": r"\(ushlab turish\s*([^)]*)\)"}[lg], t)
            if hm and not re.fullmatch(r"\s*(?:до\s*|gacha\s*|\d)[\d\s\-–.,]*(?:с|сек|мин|s|daqiqa|сония|soniya|min)?\s*", hm.group(1)):
                add(bucket, r, f, "ext", "dosage_description_garbled_hold", "high", f"default_hold={r.get('default_hold')!r} -> {hm.group(0)!r}")
        elif lg == "en":
            for m in CYR_CH.finditer(t):
                add(bucket, r, f, sc, "en_cyrillic_bleed", "high", ctx(t, m))
    # ---- key / list parity checks ----
    for f in ("display_name", "instructions"):
        dct = r.get(f) or {}
        if "uz" in dct and dct.get("uz") != dct.get("uz-Latn"):
            a, b = str(dct.get("uz")), str(dct.get("uz-Latn"))
            k = next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)))
            add("uz_latn_defects", r, f"{f}.uz", "core", "uz_vs_uz_latn_mismatch", "high",
                f"first_diff_at={k} len_uz={len(a)} len_uzLatn={len(b)} uz=…{a[max(0,k-30):k+50]!r} uz-Latn=…{b[max(0,k-30):k+50]!r}")
    loc = (cp(r).get("safety") or {}).get("localized") or {}
    n_en = len((loc.get("en") or {}).get("stop_criteria") or [])
    for lg, bucket in (("ru", "ru_defects"), ("uz-Cyrl", "uz_cyrl_defects"), ("uz-Latn", "uz_latn_defects")):
        n = len((loc.get(lg) or {}).get("stop_criteria") or [])
        if n != n_en:
            add(bucket, r, f"clinical_profile.safety.localized.{lg}.stop_criteria", "core", "stop_criteria_count_mismatch_vs_en",
                "high", f"en={n_en} {lg}={n}")
    si = cp(r).get("structured_instructions") or {}
    ne = len((si.get("en") or {}).get("equipment") or [])
    for lg, bucket in (("ru", "ru_defects"), ("uz-Cyrl", "uz_cyrl_defects"), ("uz-Latn", "uz_latn_defects")):
        n = len((si.get(lg) or {}).get("equipment") or [])
        if n != ne:
            add(bucket, r, f"clinical_profile.structured_instructions.{lg}.equipment", "core", "equipment_list_count_mismatch_vs_en",
                "medium", f"en={ne} {lg}={n}")
    pc = r.get("progression_criteria") or ""
    lp = ((cp(r).get("progression_regression") or {}).get("localized_progression") or {}).get("en") or ""
    if pc and lp and pc != lp:
        tmpl = LP_FREQ[lp] >= 10
        add("en_defects", r, "clinical_profile.progression_regression.localized_progression.*", "core",
            "localized_progression_is_generic_template_not_row_progression" if tmpl else "progression_criteria_vs_localized_progression_en_paraphrase",
            "high" if tmpl else "low", f"progression_criteria={pc[:110]!r} | localized_progression.en={lp[:110]!r}",
            extra={"template_rows": LP_FREQ[lp]})

summ = {}
for b, L in D.items():
    c = C.Counter((d["category"], d["scope"], d["status"]) for d in L)
    rows_by = C.defaultdict(set)
    for d in L:
        rows_by[(d["category"], d["scope"])].add(d["exercise_id"])
    summ[b] = {"total_findings": len(L),
               "by_category": {f"{k[0]}|{k[1]}|{k[2]}": v for k, v in sorted(c.items())},
               "distinct_rows_by_category": {f"{k[0]}|{k[1]}": len(v) for k, v in sorted(rows_by.items())},
               "fingerprint_locked_findings": sum(d["fingerprint_locked_field"] for d in L)}
summ["fix_simulation_uzc"] = fix_sim
summ["population"] = {"active": len(A), "offerable": sum(offerable(r) for r in A), "pending_review": sum(not offerable(r) for r in A)}
json.dump({"summary": summ, **D}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(summ, ensure_ascii=False, indent=1))
