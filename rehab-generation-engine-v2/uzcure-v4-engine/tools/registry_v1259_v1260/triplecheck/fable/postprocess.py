import json, sys
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import S
p = S + r"\audit_v1260\fable_v1260_triplecheck_findings.json"
F = json.load(open(p, encoding="utf-8"))
F["uz_cyrl_defects"] = [d for d in F["uz_cyrl_defects"] if d["category"] != "uzc_russian_function_word"]
F["summary"]["uz_cyrl_defects"].pop("uzc_russian_function_word", None)
checked = ["empty_or_null", "mojibake_or_control_char", "placeholder_token", "uzc_o_apostrophe", "uzc_stray_apostrophe_in_cyrillic_word",
           "uzc_russian_only_letter", "uzc_identical_to_ru", "uzl_cyrillic_bleed", "uzl_noncanonical_okina", "uzl_identical_to_en",
           "ru_uzbek_letter_bleed", "ru_uzbek_okina_bleed", "ru_identical_to_en", "ru_truncation_suspect_length_ratio", "ru_truncation_ellipsis",
           "en_cyrillic_bleed", "stop_criteria_count_mismatch_vs_en", "equipment_list_count_mismatch_vs_en"]
present = {d["category"] for b in ("uz_cyrl_defects", "uz_latn_defects", "ru_defects", "en_source_defects") for d in F[b]}
F["zero_result_checks"] = {c: 0 for c in checked if c not in present}
assert len(F["zero_result_checks"]) == len(checked), set(checked) & present
F["refuted_hypotheses"] = [
 "Mojibake: first-pass regex hit genuine Russian 'КРР»'/'ДКР»'/'Рёберное' (single Р+» / Р+ё pairs); context-checked rule (>=2 consecutive cp1251 pairs, U+FFFD, control/zero-width chars) => 0 genuine mojibake in 100% of text units.",
 "uz-Cyrl 'no Uzbek-specific letters' heuristic: flagged valid Uzbek sentences (e.g. 'Реанимацияда шифт осма тизими ...'); discarded, not a defect class.",
 "uz-Cyrl identical-to-ru: 198/203 first-pass hits were the loanword 'Пульсоксиметр' (identical in both languages); with >=4-word threshold => 0.",
 "uz-Cyrl Russian function word 'на ... на' in V1259_W8_CORE_139 is the valid Uzbek correlative 'на ... на' (neither ... nor); removed (0 Russian function-word defects).",
 "G12 first-pass (row.video_managed_object_id == media_association.asset_id) compared two different id spaces; correct join to prod_managed_media.id => 957/957 resolve and content_sha256 matches.",
 "RU polarity first-pass counted 'unsafe' (RU 'небезопасно' keeps polarity) and descriptive 'no/not'; strict imperative cues kept as defects, weak cues reported separately as low-confidence candidates.",
 "Engine stem audit first-pass treated '_sci' stems as left-boundary violations; corrected so 'lumbar_sci'/'thoracic_sci' are valid SCI hits; only '_sciatic'/'_scissor' remain wrong.",
]
json.dump(F, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
print(len(F["uz_cyrl_defects"]), F["zero_result_checks"])
