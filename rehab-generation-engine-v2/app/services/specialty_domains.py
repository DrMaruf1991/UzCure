"""Specialty -> clinical search domain, display name, and guideline bodies.

WHY THIS EXISTS
---------------
A cardiologist's journal feed contained only cardiac REHABILITATION papers.
Not because of a ranking quirk — the query was built that way, three times over:

  1. education_news_worker.py  condition   = f"{specialty} rehabilitation"
  2. education_news_worker.py  intervention= "rehabilitation"
  3. pubmed_service.py         query       = "... AND (rehabilitation OR
                                              physical therapy) AND ..."

so the PubMed query for a cardiologist was literally

    (cardiology rehabilitation) AND (rehabilitation)
      AND (rehabilitation OR physical therapy) AND ...

Three independent AND clauses, each narrowing to rehab. General cardiology and
cardiac surgery could not appear no matter how much matching evidence existed.

That is correct for PATIENT plan generation, which is a rehabilitation product.
It is wrong for a doctor's evidence feed: a cardiologist practises cardiology,
not cardio-rehab, and the feed has to cover the specialty AND its surgical and
sub-specialty neighbours.

WHAT THIS MODULE PROVIDES
-------------------------
`domain_terms(specialty)` -> the OR-set of clinical terms that a doctor of that
specialty should receive evidence about, including the surgical counterpart.
`society_terms(specialty)` -> the acknowledged societies whose guidelines count.
`SPECIALTY_LABELS[key]` -> the practitioner title in en / ru / uz / uz-Cyrl.

Both are plain data, unit-tested, with an honest fallback: an unknown specialty
returns the specialty itself rather than silently substituting rehabilitation.

THE VOCABULARY AND ITS SOURCES (recorded 2026-09-17, ADD-SPEC-006 / 008)
-----------------------------------------------------------------------
The key list had 28 entries. A neurosurgeon, a vascular surgeon or a pathologist
had nothing to choose at sign-in, and "neurosurgery" silently became neurology.
It now covers the recognised medical specialties, on these sources:

1. UEMS (European Union of Medical Specialists), "Our structure",
   https://www.uems.eu/our-structure, read 2026-09-17: 45 Specialist Sections
   and 21 Multidisciplinary Joint Committees (MJC). Every Specialist Section is
   a key, either an existing one or a new one:
     existing key          <- UEMS section
     anesthesiology        <- Anaesthesiology
     cardiology            <- Cardiology
     dermatology           <- Dermatology and Venereology
     emergency_medicine    <- Emergency medicine
     endocrinology         <- Endocrinology
     gastroenterology      <- Gastroenterology & hepatology
     general_surgery       <- Surgery
     geriatrics            <- Geriatrics
     hematology            <- General Haematology
     infectious_disease    <- Infectious diseases
     internal_medicine     <- Internal medicine
     nephrology / neurology / ophthalmology / psychiatry / rheumatology /
     urology / radiology   <- the section of the same name
     obstetrics_gynecology <- Gynaecology & Obstetrics
     oncology              <- Medical oncology
     orthopedics           <- Orthopaedics & Traumatology
     otolaryngology        <- Otorhinolaryngology
     pediatrics            <- Paediatrics
     pulmonology           <- Pneumology
     rehabilitation        <- Physical and rehabilitation medicine
     new key               <- UEMS section
     allergology, cardiac_surgery, child_adolescent_psychiatry,
     clinical_neurophysiology, laboratory_medicine (Laboratory medicine /
     Medical biopathology), medical_genetics, medical_microbiology,
     neurosurgery, nuclear_medicine, occupational_medicine,
     oral_maxillofacial_surgery, pathology, pediatric_surgery,
     clinical_pharmacology (Pharmacology), plastic_surgery (Plastic,
     reconstructive & aesthetic surgery), public_health (Public health
     medicine), radiation_oncology (Radiation Oncology & Radiotherapy),
     sports_medicine, thoracic_surgery, vascular_surgery.
   MJCs that are a practising specialty with its own trained physicians:
     pain_medicine (existing; MJC Pain medicine), palliative_medicine (MJC
     Palliative Care). MJC Intensive care medicine was the key
     `intensive_care_medicine` until the second pass below retired it into
     `anesthesiology`.
   The other MJCs (adolescent medicine, breast care, disaster medicine, immune
   mediated disease, infection control, manual medicine, medical balneology,
   NASCE, oncology, paediatric urology, perinatal & infant mental health,
   phlebology, rare & undiagnosed diseases, sexual medicine, spine surgery,
   upper-GI surgery, wound healing) are cross-specialty competences. They are
   not keys; typed as subspecialties they resolve to a parent by stem.
2. UEMS European Training Requirements list,
   https://www.uems.eu/european-training-requirements, read 2026-09-17:
   Neonatology has its own ETR -> `neonatology`.
3. Russian Federation Ministry of Health Order No. 700n of 07.10.2015 (ed.
   09.12.2019), nomenclature of specialties with higher medical education,
   read 2026-09-17 via legalacts.ru. The Russian-language health nomenclature
   Uzbekistan's system shares; used for Russian naming and for three
   specialties that are national-list specialties but not UEMS sections:
   Судебно-медицинская экспертиза -> `forensic_medicine`,
   Трансфузиология -> `transfusion_medicine`, Фтизиатрия -> `phthisiology`,
   and Травматология и ортопедия, whose trauma practitioners are
   `traumatology` (ADD-SPEC-008).
4. Family medicine (`family_medicine`) is not a UEMS section (general practice
   is represented by UEMO / WONCA Europe); it is a first-contact specialty in
   Uzbekistan ("Oilaviy shifokor") and stays.
5. THE REGIONAL NOMENCLATURE (second pass, 2026-09-17, after OPUS-6's review).
   Uzbekistan Minister of Health order of 12.05.2021 No. 6, Ministry of Justice
   registration 3303, annex 1 as amended by order No. 27 of 22.07.2023
   (registration 3303-1): "Тиббий фаолият амалга ошириладиган тиббий
   ихтисосликлар турлари номенклатураси", https://lex.uz/docs/5422572, read
   2026-09-17. The product serves Uzbekistan and the user asked for ALL medical
   specialties, so this list, not UEMS scope, decides what a doctor must find.
   Every key records its entry in `SPECIALTY_SOURCES`; `REGIONAL_QUALIFICATION`
   holds the Uzbek entry text. Rule applied:
   - every main specialty (master's / clinical residency column) of sections
     I "Даволаш иши", II "Педиатрия иши", III "Тиббий профилактика иши", IV
     "Стоматология" and V "Тиббий биологик иш" is a key;
   - an additional specialisation (third column) is a key when it is the title
     a doctor practises under and the review named it or it was already a key
     (physiotherapy, exercise therapy, psychotherapy; gastroenterology,
     cardiac surgery, ...). The others (toxicology, endoscopy, dietology,
     medical cosmetology, surdology, andrology, combustiology, the onco-/phthisio-
     subspecialties, the paediatric organ subspecialties, ...) resolve as
     subspecialties of their parent;
   - NOT keys, with the reason: item 41 Морфология (a basic-science master's
     with no clinical residency and no clinical guideline bodies), section VI
     bioengineering and VII clinical psychology (no physician specialty listed),
     section VIII Халқ табобати (folk medicine: MyHub is grounded in
     international guidelines, ADD-SPEC-004, and it has none).
   - Functional diagnostics and ultrasound diagnostics (Order 700n) are NOT in
     Order 3303; ultrasound is practised under Тиббий радиология there, so
     "ultrasound diagnostics" resolves to `radiology`, and functional
     diagnostics (ECG, spirometry, EEG across several keys) is not a key.
   Anesthesia and intensive care are ONE regional qualification (item 2,
   "Анестезиология ва реаниматология"), so they are one key, `anesthesiology`,
   titled Анестезиолог-реаниматолог. `intensive_care_medicine` (a key from
   b2543540 until this pass) is retired: it is no longer listed, it resolves to
   `anesthesiology` everywhere, and GET /eb-feed/specialties still labels it
   (`RETIRED_SPECIALTY_KEYS`) so a stored profile never shows a raw key.
   The uz / uz-Cyrl titles follow the order's wording where it names the field
   (Даволаш физкультураси, Ядровий тиббиёт); the order names fields, not
   practitioner titles, so the titles themselves are NOT VERIFIED by a cited
   source or a native clinical reviewer.

DENTISTRY. The first pass left dentistry out on UEMS scope. In Uzbekistan the
dentist is a physician licensed under section IV "Стоматология" of Order 3303,
and the user asked for all medical specialties, so each dental main specialty
is a key. Oral and maxillofacial surgery (item 46, and a UEMS section) stays
its own key, distinct from the dental surgeon (item 45, "Хирургик
стоматология (оғиз бўшлиғи)").

ONE LOCAL QUALIFICATION, ONE ENTRY. A doctor must never face two entries for
one regional qualification without titles that tell them apart. Keys that share
an Order 3303 entry are declared in `SHARED_QUALIFICATIONS` with the reason each
is still separate, and a test fails on any undeclared overlap.

TRAUMATOLOGY AND ORTHOPEDICS. In Uzbekistan and Russia the qualification is
commonly "травматолог-ортопед". `orthopedics` (stored data, the UEMS section
Orthopaedics & Traumatology) stays the orthopaedic key; `traumatology` is the
selectable key for a doctor who practises as a traumatologist. The two are
ALLIED: either may list the other as a subspecialty, so a combined
travmatolog-ortoped records both halves.

LABELS ARE PRACTITIONER TITLES (ADD-SPEC-008): the doctor picks what they are,
"Neurologist" / "Невролог" / "Nevrolog" / "Невролог", not "Neurology". Uzbek
Latin writes oʻ / gʻ with U+02BB, as the O'zbek lotin alifbosi and the web
label table do. Titles built on a Greek root keep the loan form used in
Uzbekistan (neyroxirurg, kardioxirurg); descriptive ones use "jarroh" (Yuz-jagʻ
jarrohi). The previous field-name labels, and field names for the new keys,
stay accepted as INPUT (see `_FIELD_NAMES`), never displayed.
"""

from __future__ import annotations

# Canonical specialty -> clinical domains. The KEY is the normalised specialty
# (see eb_ingestion_service.SPECIALTY_ALIASES). Each entry deliberately
# includes the medical AND surgical arms: a cardiologist reads cardiac-surgery
# trials, a neurologist reads neurosurgical ones. Terms are MeSH headings or
# PubMed phrases, lower-case, and quoted as phrases when the query is built.
SPECIALTY_DOMAINS: dict[str, tuple[str, ...]] = {
    "cardiology": (
        "cardiology",
        "cardiac surgery",
        "cardiovascular diseases",
        "interventional cardiology",
        "electrophysiology",
        "heart failure",
    ),
    "neurology": (
        "neurology",
        "neurosurgery",
        "cerebrovascular disorders",
        "stroke",
        "epilepsy",
        "movement disorders",
    ),
    "orthopedics": (
        "orthopedics",
        "orthopedic procedures",
        "sports medicine",
        "traumatology",
        "arthroplasty",
        "spine surgery",
    ),
    "pulmonology": (
        "pulmonary medicine",
        "thoracic surgery",
        "respiratory tract diseases",
        "critical care",
    ),
    "rheumatology": (
        "rheumatology",
        "rheumatic diseases",
        "autoimmune diseases",
        "musculoskeletal diseases",
    ),
    "geriatrics": ("geriatrics", "gerontology", "aging", "frailty"),
    "pain_medicine": ("pain management", "anesthesiology", "analgesia", "chronic pain"),
    "rehabilitation": (
        "rehabilitation",
        "physical and rehabilitation medicine",
        "physical therapy modalities",
        "exercise therapy",
    ),
    "radiology": (
        "radiology",
        "diagnostic imaging",
        "interventional radiology",
        "neuroradiology",
        "abdominal imaging",
        "magnetic resonance imaging",
    ),
    "oncology": (
        "medical oncology",
        "radiation oncology",
        "surgical oncology",
        "neoplasms",
    ),
    "endocrinology": (
        "endocrinology",
        "diabetes mellitus",
        "metabolic diseases",
        "thyroid diseases",
    ),
    "gastroenterology": (
        "gastroenterology",
        "hepatology",
        "digestive system surgical procedures",
        "endoscopy",
    ),
    "nephrology": ("nephrology", "renal dialysis", "kidney diseases", "renal transplantation"),
    "urology": ("urology", "urologic surgical procedures", "urogenital diseases"),
    "psychiatry": ("psychiatry", "mental disorders", "psychotherapy"),
    "pediatrics": ("pediatrics", "neonatology", "child development"),
    "obstetrics_gynecology": (
        "obstetrics",
        "gynecology",
        "gynecologic surgical procedures",
        "maternal health",
    ),
    "dermatology": ("dermatology", "skin diseases", "dermatologic surgical procedures"),
    "ophthalmology": ("ophthalmology", "eye diseases", "ophthalmologic surgical procedures"),
    "otolaryngology": (
        "otolaryngology",
        "otorhinolaryngologic surgical procedures",
        "head and neck surgery",
    ),
    "infectious_disease": (
        "communicable diseases",
        "infectious disease medicine",
        "antimicrobial stewardship",
    ),
    "hematology": ("hematology", "hematologic diseases", "blood transfusion"),
    "immunology": ("allergy and immunology", "hypersensitivity", "immune system diseases"),
    "emergency_medicine": ("emergency medicine", "emergency treatment", "resuscitation"),
    # Since 2026-09-17 also the intensive-care half of the single regional qualification
    # "Анестезиология ва реаниматология" (was: anesthesiology, anesthesia, perioperative care).
    "anesthesiology": (
        "anesthesiology",
        "anesthesia",
        "perioperative care",
        "critical care",
        "intensive care units",
        "critical illness",
        "respiration, artificial",
        "sepsis",
    ),
    "general_surgery": ("general surgery", "surgical procedures, operative", "postoperative care"),
    "family_medicine": ("family practice", "primary health care", "general practice"),
    "internal_medicine": ("internal medicine", "primary health care"),
    # ── Added 2026-09-17 (see module docstring for the source of each) ──
    "allergology": (
        "allergy and immunology",
        "anaphylaxis",
        "food hypersensitivity",
        "rhinitis, allergic",
        "drug hypersensitivity",
        "desensitization, immunologic",
    ),
    "cardiac_surgery": (
        "cardiac surgical procedures",
        "cardiac surgery",
        "coronary artery bypass",
        "heart valve prosthesis implantation",
        "cardiopulmonary bypass",
        "heart transplantation",
    ),
    "child_adolescent_psychiatry": (
        "child psychiatry",
        "adolescent psychiatry",
        "neurodevelopmental disorders",
        "autism spectrum disorder",
        "attention deficit disorder with hyperactivity",
    ),
    "clinical_neurophysiology": (
        "clinical neurophysiology",
        "electroencephalography",
        "electromyography",
        "neural conduction",
        "evoked potentials",
        "intraoperative neurophysiological monitoring",
    ),
    "clinical_pharmacology": (
        "clinical pharmacology",
        "pharmacokinetics",
        "drug interactions",
        "drug-related side effects and adverse reactions",
        "pharmacovigilance",
    ),
    "forensic_medicine": (
        "forensic medicine",
        "forensic pathology",
        "autopsy",
        "cause of death",
        "forensic toxicology",
    ),
    "laboratory_medicine": (
        "clinical laboratory techniques",
        "clinical chemistry tests",
        "laboratory medicine",
        "biomarkers",
        "point-of-care testing",
    ),
    "medical_genetics": (
        "medical genetics",
        "genetic testing",
        "genetic diseases, inborn",
        "genetic counseling",
        "genomics",
    ),
    "medical_microbiology": (
        "clinical microbiology",
        "microbiological techniques",
        "microbial sensitivity tests",
        "drug resistance, bacterial",
        "bacterial infections",
    ),
    "neonatology": (
        "neonatology",
        "infant, newborn",
        "infant, premature",
        "intensive care units, neonatal",
        "infant, newborn, diseases",
    ),
    "neurosurgery": (
        "neurosurgery",
        "neurosurgical procedures",
        "brain neoplasms",
        "brain injuries, traumatic",
        "intracranial aneurysm",
        "hydrocephalus",
    ),
    "nuclear_medicine": (
        "nuclear medicine",
        "radionuclide imaging",
        "positron-emission tomography",
        "radiopharmaceuticals",
        "theranostics",
    ),
    "occupational_medicine": (
        "occupational medicine",
        "occupational diseases",
        "occupational exposure",
        "occupational health",
    ),
    "oral_maxillofacial_surgery": (
        "oral and maxillofacial surgery",
        "surgery, oral",
        "maxillofacial injuries",
        "orthognathic surgical procedures",
        "jaw diseases",
    ),
    "palliative_medicine": (
        "palliative care",
        "palliative medicine",
        "hospice care",
        "terminal care",
        "advance care planning",
    ),
    "pathology": (
        "pathology, surgical",
        "pathology, clinical",
        "histopathology",
        "immunohistochemistry",
        "biopsy",
    ),
    "pediatric_surgery": (
        "pediatric surgery",
        "congenital abnormalities",
        "surgical procedures in children",
        "minimally invasive surgical procedures in children",
    ),
    "phthisiology": (
        "tuberculosis",
        "tuberculosis, pulmonary",
        "tuberculosis, multidrug-resistant",
        "latent tuberculosis",
        "antitubercular agents",
    ),
    "plastic_surgery": (
        "plastic surgery",
        "reconstructive surgical procedures",
        "surgical flaps",
        "burns",
        "cosmetic techniques",
    ),
    "public_health": (
        "public health",
        "epidemiology",
        "preventive medicine",
        "health policy",
        "global health",
    ),
    "radiation_oncology": (
        "radiation oncology",
        "radiotherapy",
        "radiosurgery",
        "brachytherapy",
        "radiotherapy, intensity-modulated",
    ),
    "sports_medicine": (
        "sports medicine",
        "athletic injuries",
        "exercise",
        "physical fitness",
        "doping in sports",
    ),
    "thoracic_surgery": (
        "thoracic surgery",
        "thoracic surgical procedures",
        "thoracic surgery, video-assisted",
        "lung neoplasms",
        "esophageal neoplasms",
    ),
    "transfusion_medicine": (
        "transfusion medicine",
        "blood transfusion",
        "blood banks",
        "blood component transfusion",
        "patient blood management",
    ),
    "traumatology": (
        "traumatology",
        "wounds and injuries",
        "fractures, bone",
        "fracture fixation",
        "multiple trauma",
    ),
    "vascular_surgery": (
        "vascular surgical procedures",
        "vascular surgery",
        "aortic aneurysm",
        "peripheral arterial disease",
        "carotid stenosis",
        "endovascular procedures",
    ),
    # ── Added 2026-09-17, second pass: Uzbekistan's Order 3303 (see SPECIALTY_SOURCES) ──
    "physiotherapy": (
        "electric stimulation therapy",
        "ultrasonic therapy",
        "laser therapy",
        "magnetic field therapy",
        "balneology",
        "hyperthermia, induced",
    ),
    "exercise_therapy": (
        "exercise therapy",
        "resistance training",
        "exercise movement techniques",
        "kinesiotherapy",
        "therapeutic exercise",
    ),
    "psychotherapy": (
        "psychotherapy",
        "cognitive behavioral therapy",
        "psychotherapy, group",
        "mindfulness",
        "psychotherapeutic processes",
    ),
    "medical_psychology": (
        "psychology, medical",
        "health psychology",
        "neuropsychological tests",
        "psychological tests",
        "psychophysiology",
    ),
    "narcology": (
        "substance-related disorders",
        "alcoholism",
        "opioid-related disorders",
        "addiction medicine",
        "opiate substitution treatment",
    ),
    "pediatric_anesthesiology": (
        "pediatric anesthesia",
        "intensive care units, pediatric",
        "pediatric critical care",
        "pediatric resuscitation",
    ),
    "pediatric_infectious_disease": (
        "pediatric infectious diseases",
        "infections in children",
        "childhood infections",
        "immunization schedule",
    ),
    "pediatric_adolescent_gynecology": (
        "pediatric and adolescent gynecology",
        "puberty, precocious",
        "menstruation disturbances",
        "genital diseases, female",
        "adolescent health",
    ),
    "hygiene": (
        "hygiene",
        "sanitation",
        "preventive health services",
        "hand hygiene",
        "environmental health",
    ),
    "child_adolescent_hygiene": (
        "school health services",
        "child health",
        "adolescent health",
        "child nutritional physiological phenomena",
        "school hygiene",
    ),
    "communal_hygiene": (
        "sanitation",
        "water supply",
        "air pollution",
        "housing",
        "waste management",
    ),
    "occupational_hygiene": (
        "occupational hygiene",
        "air pollutants, occupational",
        "noise, occupational",
        "ergonomics",
        "occupational exposure",
    ),
    "nutritiology": (
        "nutritional sciences",
        "food safety",
        "diet",
        "nutrition policy",
        "food hygiene",
    ),
    "epidemiology": (
        "epidemiology",
        "epidemiological monitoring",
        "disease outbreaks",
        "communicable disease control",
        "infection control",
    ),
    "bacteriology": (
        "bacteriology",
        "bacteria",
        "bacterial infections",
        "bacteriological techniques",
        "drug resistance, bacterial",
    ),
    "virology": (
        "virology",
        "virus diseases",
        "viruses",
        "viral load",
        "antiviral agents",
    ),
    "environmental_health": (
        "environmental health",
        "environmental exposure",
        "environmental pollution",
        "climate change",
        "ecology",
    ),
    "dentistry": (
        "dentistry",
        "stomatognathic diseases",
        "oral health",
        "tooth diseases",
        "dental caries",
    ),
    "therapeutic_dentistry": (
        "dentistry, operative",
        "endodontics",
        "dental pulp diseases",
        "dental restoration, permanent",
        "dental caries",
    ),
    "prosthetic_dentistry": (
        "prosthodontics",
        "dental prosthesis",
        "denture, complete",
        "crowns",
        "dental implants",
    ),
    "surgical_dentistry": (
        "surgery, oral",
        "tooth extraction",
        "oral surgical procedures",
        "tooth, impacted",
        "alveolar bone loss",
    ),
    "pediatric_dentistry": (
        "pediatric dentistry",
        "tooth, deciduous",
        "oral health",
        "dental caries",
    ),
    "pediatric_therapeutic_dentistry": (
        "pediatric dentistry",
        "tooth, deciduous",
        "pit and fissure sealants",
        "pulpotomy",
    ),
    "pediatric_surgical_dentistry": (
        "pediatric dentistry",
        "tooth extraction",
        "oral surgical procedures",
        "cleft palate",
    ),
    "orthodontics": (
        "orthodontics",
        "malocclusion",
        "orthodontic appliances",
        "tooth movement techniques",
        "cephalometry",
    ),
    "dental_implantology": (
        "dental implants",
        "dental implantation, endosseous",
        "alveolar ridge augmentation",
        "peri-implantitis",
        "osseointegration",
    ),
    "periodontology": (
        "periodontics",
        "periodontal diseases",
        "periodontitis",
        "gingivitis",
        "dental plaque",
    ),
}

# Internationally acknowledged societies whose guidelines should surface for a
# specialty. Codes are what appears in a PubMed corporate-author / title field,
# and they are ORed into the query as "<code>"[Title/Abstract].
#
# Real bodies only. Some real bodies are deliberately LEFT OUT because their
# acronym is a common clinical abbreviation that would flood the query:
#   CNS  (Congress of Neurological Surgeons)   = central nervous system
#   STS  (Society of Thoracic Surgeons)        = soft-tissue sarcoma
#   EAPC (European Association for Palliative Care) = estimated annual percent change
#   ESP  (European Society of Pathology)       = erector spinae plane block
#   CAP  (College of American Pathologists)    = community-acquired pneumonia
#   ASM  (American Society for Microbiology)   = anti-seizure medication
#   EBA  (European Blood Alliance)             = evidence-based approach
#   ACP  (American College of Physicians)      = advance care planning
SPECIALTY_SOCIETIES: dict[str, tuple[str, ...]] = {
    "cardiology": ("ESC", "ACC", "AHA", "EACTS", "HRS"),
    "neurology": ("AAN", "EAN", "ESO", "AANS", "WSO"),
    "orthopedics": ("AAOS", "EFORT", "ISAKOS", "AOSSM"),
    "pulmonology": ("ERS", "ATS", "GOLD", "BTS"),
    "rheumatology": ("EULAR", "ACR", "ASAS"),
    "radiology": ("ESR", "RSNA", "ACR", "ESGAR", "ASNR", "ESOR", "ECR"),
    "oncology": ("ESMO", "ASCO", "NCCN", "EORTC"),
    "endocrinology": ("ADA", "EASD", "ATA", "ENDO"),
    "gastroenterology": ("ESGE", "AGA", "EASL", "ACG", "UEG"),
    "nephrology": ("KDIGO", "ERA", "ASN"),
    "urology": ("EAU", "AUA"),
    "psychiatry": ("APA", "EPA", "NICE"),
    "pediatrics": ("AAP", "ESPGHAN", "EAP"),
    "obstetrics_gynecology": ("ACOG", "RCOG", "FIGO", "ESHRE"),
    "dermatology": ("EADV", "AAD"),
    "ophthalmology": ("ESCRS", "AAO", "EURETINA"),
    "otolaryngology": ("AAO-HNS", "EUFOS"),
    "infectious_disease": ("IDSA", "ESCMID", "WHO"),
    "hematology": ("EHA", "ASH", "ISTH"),
    "immunology": ("EAACI", "AAAAI"),
    "emergency_medicine": ("ACEP", "EUSEM", "ERC"),
    "anesthesiology": ("ESAIC", "ASA", "ESICM", "SCCM"),
    "general_surgery": ("ACS", "EAES", "SAGES"),
    "rehabilitation": ("ISPRM", "AAPMR", "ESPRM", "WHO"),
    "geriatrics": ("EUGMS", "AGS", "BGS"),
    "pain_medicine": ("IASP", "EFIC", "ASRA"),
    # These two had no entry, so their doctors got no guideline bodies at all.
    "family_medicine": ("WONCA", "AAFP"),
    "internal_medicine": ("EFIM", "ISIM"),
    # ── Added 2026-09-17 ──
    "allergology": ("EAACI", "AAAAI", "WAO"),
    "cardiac_surgery": ("EACTS", "AATS", "ESC"),
    "child_adolescent_psychiatry": ("AACAP", "ESCAP", "IACAPAP"),
    "clinical_neurophysiology": ("IFCN", "ACNS", "AANEM"),
    "clinical_pharmacology": ("EACPT", "ASCPT", "IUPHAR"),
    "forensic_medicine": ("IALM", "ECLM", "AAFS"),
    "laboratory_medicine": ("IFCC", "EFLM", "CLSI"),
    "medical_genetics": ("ACMG", "ESHG"),
    "medical_microbiology": ("ESCMID", "EUCAST", "CLSI"),
    "neonatology": ("ESPR", "AAP", "ILCOR"),
    "neurosurgery": ("EANS", "AANS", "WFNS"),
    "nuclear_medicine": ("EANM", "SNMMI", "IAEA"),
    "occupational_medicine": ("ICOH", "ACOEM"),
    "oral_maxillofacial_surgery": ("EACMFS", "AAOMS", "IAOMS"),
    "palliative_medicine": ("AAHPM", "IAHPC", "WHO"),
    "pathology": ("ICCR", "USCAP"),
    "pediatric_surgery": ("EUPSA", "APSA"),
    "phthisiology": ("WHO", "ERS", "ATS", "IUATLD"),
    "plastic_surgery": ("ESPRAS", "ASPS", "IPRAS"),
    "public_health": ("WHO", "ECDC", "EUPHA", "ASPHER"),
    "radiation_oncology": ("ESTRO", "ASTRO"),
    "sports_medicine": ("FIMS", "ACSM", "EFSMA"),
    "thoracic_surgery": ("ESTS", "AATS"),
    "transfusion_medicine": ("ISBT", "AABB"),
    "traumatology": ("ESTES", "AAST", "EFORT"),
    "vascular_surgery": ("ESVS", "SVS"),
    # ── Added 2026-09-17, second pass ──
    # Also left out as colliding acronyms: ADA (American Dental Association; the
    # American Diabetes Association is endocrinology's), AAO (orthodontists;
    # ophthalmology's), AAP (periodontology; pediatrics'), EPA (prosthodontics;
    # psychiatry's), EOS (= eosinophils), BPS (British Psychological Society).
    "physiotherapy": ("ISPRM", "ESPRM"),
    "exercise_therapy": ("ACSM", "ISPRM", "ESPRM"),
    "psychotherapy": ("APA", "WPA", "NICE"),
    "medical_psychology": ("APA", "EFPA"),
    "narcology": ("ISAM", "ASAM", "UNODC", "WHO"),
    "pediatric_anesthesiology": ("ESPA", "ESPNIC"),
    "pediatric_infectious_disease": ("ESPID", "PIDS", "WHO"),
    "pediatric_adolescent_gynecology": ("NASPAG", "FIGIJ", "EURAPAG"),
    "hygiene": ("WHO", "ECDC", "EUPHA"),
    "child_adolescent_hygiene": ("WHO", "UNICEF", "AAP"),
    "communal_hygiene": ("WHO", "UNEP"),
    "occupational_hygiene": ("ICOH", "IOHA", "ILO"),
    "nutritiology": ("WHO", "FAO", "EFSA"),
    "epidemiology": ("WHO", "ECDC", "CDC", "IEA"),
    "bacteriology": ("ESCMID", "EUCAST", "CLSI"),
    "virology": ("ESCV", "ICTV", "WHO"),
    "environmental_health": ("WHO", "UNEP", "EEA"),
    "dentistry": ("FDI", "IADR"),
    "therapeutic_dentistry": ("FDI", "ESE", "AAE"),
    "prosthetic_dentistry": ("FDI", "IADR"),
    "surgical_dentistry": ("IAOMS", "EACMFS", "FDI"),
    "pediatric_dentistry": ("EAPD", "AAPD", "IAPD"),
    "pediatric_therapeutic_dentistry": ("EAPD", "AAPD"),
    "pediatric_surgical_dentistry": ("EAPD", "AAPD", "IAOMS"),
    "orthodontics": ("WFO",),
    "dental_implantology": ("ITI", "EAO"),
    "periodontology": ("EFP",),
}


def _title(en: str, ru: str, uz: str, uz_cyrl: str) -> dict[str, str]:
    return {"en": en, "ru": ru, "uz": uz, "uz-Cyrl": uz_cyrl}


# The practitioner title, one per key, in each language the product ships in.
SPECIALTY_LABELS: dict[str, dict[str, str]] = {
    "allergology": _title("Allergist", "Аллерголог", "Allergolog", "Аллерголог"),
    "anesthesiology": _title(
        "Anesthesiologist-intensivist",
        "Анестезиолог-реаниматолог",
        "Anesteziolog-reanimatolog",
        "Анестезиолог-реаниматолог",
    ),
    "cardiac_surgery": _title("Cardiac surgeon", "Кардиохирург", "Kardioxirurg", "Кардиохирург"),
    "cardiology": _title("Cardiologist", "Кардиолог", "Kardiolog", "Кардиолог"),
    "child_adolescent_psychiatry": _title(
        "Child and adolescent psychiatrist",
        "Психиатр детского и подросткового возраста",
        "Bolalar va oʻsmirlar psixiatri",
        "Болалар ва ўсмирлар психиатри",
    ),
    "clinical_neurophysiology": _title(
        "Clinical neurophysiologist",
        "Клинический нейрофизиолог",
        "Klinik neyrofiziolog",
        "Клиник нейрофизиолог",
    ),
    "clinical_pharmacology": _title(
        "Clinical pharmacologist",
        "Клинический фармаколог",
        "Klinik farmakolog",
        "Клиник фармаколог",
    ),
    "dermatology": _title(
        "Dermatovenereologist", "Дерматовенеролог", "Dermatovenerolog", "Дерматовенеролог"
    ),
    "emergency_medicine": _title(
        "Emergency physician",
        "Врач экстренной медицинской помощи",
        "Shoshilinch tibbiy yordam shifokori",
        "Шошилинч тиббий ёрдам шифокори",
    ),
    "endocrinology": _title("Endocrinologist", "Эндокринолог", "Endokrinolog", "Эндокринолог"),
    "family_medicine": _title(
        "Family physician", "Семейный врач", "Oilaviy shifokor", "Оилавий шифокор"
    ),
    "forensic_medicine": _title(
        "Forensic medical examiner",
        "Судебно-медицинский эксперт",
        "Sud-tibbiy ekspert",
        "Суд-тиббий эксперт",
    ),
    "gastroenterology": _title(
        "Gastroenterologist", "Гастроэнтеролог", "Gastroenterolog", "Гастроэнтеролог"
    ),
    "general_surgery": _title("General surgeon", "Хирург", "Jarroh", "Жарроҳ"),
    "geriatrics": _title("Geriatrician", "Гериатр", "Geriatr", "Гериатр"),
    "hematology": _title("Hematologist", "Гематолог", "Gematolog", "Гематолог"),
    "immunology": _title("Immunologist", "Иммунолог", "Immunolog", "Иммунолог"),
    "infectious_disease": _title(
        "Infectious disease specialist", "Инфекционист", "Infeksionist", "Инфекционист"
    ),
    "internal_medicine": _title("Internist", "Терапевт", "Terapevt", "Терапевт"),
    "laboratory_medicine": _title(
        "Clinical laboratory physician",
        "Врач клинической лабораторной диагностики",
        "Klinik laboratoriya diagnostikasi shifokori",
        "Клиник лаборатория диагностикаси шифокори",
    ),
    "medical_genetics": _title(
        "Medical geneticist", "Врач-генетик", "Genetik shifokor", "Генетик шифокор"
    ),
    "medical_microbiology": _title(
        "Medical microbiologist", "Микробиолог", "Mikrobiolog", "Микробиолог"
    ),
    "neonatology": _title("Neonatologist", "Неонатолог", "Neonatolog", "Неонатолог"),
    "nephrology": _title("Nephrologist", "Нефролог", "Nefrolog", "Нефролог"),
    "neurology": _title("Neurologist", "Невролог", "Nevrolog", "Невролог"),
    "neurosurgery": _title("Neurosurgeon", "Нейрохирург", "Neyroxirurg", "Нейрохирург"),
    "nuclear_medicine": _title(
        "Nuclear medicine physician",
        "Врач ядерной медицины",
        "Yadroviy tibbiyot shifokori",
        "Ядровий тиббиёт шифокори",
    ),
    "obstetrics_gynecology": _title(
        "Obstetrician-gynecologist", "Акушер-гинеколог", "Akusher-ginekolog", "Акушер-гинеколог"
    ),
    "occupational_medicine": _title(
        "Occupational physician", "Профпатолог", "Profpatolog", "Профпатолог"
    ),
    "oncology": _title("Oncologist", "Онколог", "Onkolog", "Онколог"),
    "ophthalmology": _title("Ophthalmologist", "Офтальмолог", "Oftalmolog", "Офтальмолог"),
    "oral_maxillofacial_surgery": _title(
        "Oral and maxillofacial surgeon",
        "Челюстно-лицевой хирург",
        "Yuz-jagʻ jarrohi",
        "Юз-жағ жарроҳи",
    ),
    "orthopedics": _title("Orthopedic surgeon", "Ортопед", "Ortoped", "Ортопед"),
    "otolaryngology": _title(
        "Otolaryngologist (ENT)",
        "Оториноларинголог (ЛОР)",
        "Otorinolaringolog (LOR)",
        "Оториноларинголог (ЛОР)",
    ),
    # "Альголог" is the formal title. Neither Order 3303 nor Order 700n lists pain
    # medicine (a UEMS MJC); the descriptive title stays accepted as input.
    "pain_medicine": _title(
        "Pain medicine physician (algologist)", "Альголог", "Algolog", "Альголог"
    ),
    "palliative_medicine": _title(
        "Palliative care physician",
        "Врач паллиативной помощи",
        "Palliativ yordam shifokori",
        "Паллиатив ёрдам шифокори",
    ),
    "pathology": _title("Pathologist", "Патологоанатом", "Patologoanatom", "Патологоанатом"),
    "pediatric_surgery": _title(
        "Pediatric surgeon", "Детский хирург", "Bolalar jarrohi", "Болалар жарроҳи"
    ),
    "pediatrics": _title("Pediatrician", "Педиатр", "Pediatr", "Педиатр"),
    "phthisiology": _title("Phthisiatrician (TB specialist)", "Фтизиатр", "Ftiziatr", "Фтизиатр"),
    "plastic_surgery": _title(
        "Plastic surgeon", "Пластический хирург", "Plastik jarroh", "Пластик жарроҳ"
    ),
    "psychiatry": _title("Psychiatrist", "Психиатр", "Psixiatr", "Психиатр"),
    "public_health": _title(
        "Public health physician",
        "Врач общественного здравоохранения",
        "Jamoat salomatligi shifokori",
        "Жамоат саломатлиги шифокори",
    ),
    "pulmonology": _title("Pulmonologist", "Пульмонолог", "Pulmonolog", "Пульмонолог"),
    "radiation_oncology": _title(
        "Radiation oncologist", "Радиотерапевт", "Radioterapevt", "Радиотерапевт"
    ),
    # Uzbekistan licenses "Тиббий радиология" (Order 3303 item 12): X-ray, CT, MRI and
    # ultrasound under one qualification, so the title is the radiologist, not the
    # X-ray-only "рентгенолог" (served until 2026-09-17, still accepted as input).
    "radiology": _title("Radiologist", "Врач-радиолог", "Radiolog", "Радиолог"),
    "rehabilitation": _title(
        "Rehabilitation physician", "Реабилитолог", "Reabilitolog", "Реабилитолог"
    ),
    "rheumatology": _title("Rheumatologist", "Ревматолог", "Revmatolog", "Ревматолог"),
    "sports_medicine": _title(
        "Sports medicine physician",
        "Врач спортивной медицины",
        "Sport tibbiyoti shifokori",
        "Спорт тиббиёти шифокори",
    ),
    "thoracic_surgery": _title(
        "Thoracic surgeon", "Торакальный хирург", "Torakal jarroh", "Торакал жарроҳ"
    ),
    "transfusion_medicine": _title(
        "Transfusion medicine specialist", "Трансфузиолог", "Transfuziolog", "Трансфузиолог"
    ),
    "traumatology": _title("Traumatologist", "Травматолог", "Travmatolog", "Травматолог"),
    "urology": _title("Urologist", "Уролог", "Urolog", "Уролог"),
    "vascular_surgery": _title(
        "Vascular surgeon", "Сосудистый хирург", "Qon tomir jarrohi", "Қон томир жарроҳи"
    ),
    # ── Added 2026-09-17, second pass (Order 3303; see SPECIALTY_SOURCES) ──
    "physiotherapy": _title(
        "Physiotherapy physician", "Физиотерапевт", "Fizioterapevt", "Физиотерапевт"
    ),
    "exercise_therapy": _title(
        "Exercise therapy physician",
        "Врач по лечебной физкультуре",
        "Davolash fizkulturasi shifokori",
        "Даволаш физкультураси шифокори",
    ),
    "psychotherapy": _title("Psychotherapist", "Психотерапевт", "Psixoterapevt", "Психотерапевт"),
    "medical_psychology": _title(
        "Medical psychologist", "Медицинский психолог", "Tibbiy psixolog", "Тиббий психолог"
    ),
    "narcology": _title(
        "Addiction medicine physician (narcologist)", "Нарколог", "Narkolog", "Нарколог"
    ),
    "pediatric_anesthesiology": _title(
        "Pediatric anesthesiologist-intensivist",
        "Детский анестезиолог-реаниматолог",
        "Bolalar anesteziolog-reanimatologi",
        "Болалар анестезиолог-реаниматологи",
    ),
    "pediatric_infectious_disease": _title(
        "Pediatric infectious disease specialist",
        "Детский инфекционист",
        "Bolalar infeksionisti",
        "Болалар инфекционисти",
    ),
    "pediatric_adolescent_gynecology": _title(
        "Pediatric and adolescent gynecologist",
        "Детский и подростковый гинеколог",
        "Bolalar va oʻsmir qizlar ginekologi",
        "Болалар ва ўсмир қизлар гинекологи",
    ),
    "hygiene": _title(
        "Hygiene physician", "Врач-гигиенист", "Gigiyena shifokori", "Гигиена шифокори"
    ),
    "child_adolescent_hygiene": _title(
        "Child and adolescent hygiene physician",
        "Врач по гигиене детей и подростков",
        "Bolalar va oʻsmirlar gigiyenasi shifokori",
        "Болалар ва ўсмирлар гигиенаси шифокори",
    ),
    "communal_hygiene": _title(
        "Communal hygiene physician",
        "Врач по коммунальной гигиене",
        "Kommunal gigiyena shifokori",
        "Коммунал гигиена шифокори",
    ),
    "occupational_hygiene": _title(
        "Occupational hygiene physician",
        "Врач по гигиене труда",
        "Mehnat gigiyenasi shifokori",
        "Меҳнат гигиенаси шифокори",
    ),
    "nutritiology": _title(
        "Nutrition hygiene physician", "Врач-нутрициолог", "Nutritsiolog", "Нутрициолог"
    ),
    "epidemiology": _title("Epidemiologist", "Эпидемиолог", "Epidemiolog", "Эпидемиолог"),
    "bacteriology": _title("Bacteriologist", "Бактериолог", "Bakteriolog", "Бактериолог"),
    "virology": _title("Virologist", "Вирусолог", "Virusolog", "Вирусолог"),
    "environmental_health": _title(
        "Environmental health physician",
        "Врач по гигиене окружающей среды",
        "Atrof-muhit va inson salomatligi shifokori",
        "Атроф-муҳит ва инсон саломатлиги шифокори",
    ),
    "dentistry": _title("Dentist", "Врач-стоматолог", "Stomatolog", "Стоматолог"),
    "therapeutic_dentistry": _title(
        "Restorative dentist", "Стоматолог-терапевт", "Stomatolog-terapevt", "Стоматолог-терапевт"
    ),
    "prosthetic_dentistry": _title(
        "Prosthodontist", "Стоматолог-ортопед", "Stomatolog-ortoped", "Стоматолог-ортопед"
    ),
    "surgical_dentistry": _title(
        "Dental surgeon", "Стоматолог-хирург", "Stomatolog-jarroh", "Стоматолог-жарроҳ"
    ),
    "pediatric_dentistry": _title(
        "Pediatric dentist", "Детский стоматолог", "Bolalar stomatologi", "Болалар стоматологи"
    ),
    "pediatric_therapeutic_dentistry": _title(
        "Pediatric restorative dentist",
        "Детский стоматолог-терапевт",
        "Bolalar stomatolog-terapevti",
        "Болалар стоматолог-терапевти",
    ),
    "pediatric_surgical_dentistry": _title(
        "Pediatric dental surgeon",
        "Детский стоматолог-хирург",
        "Bolalar stomatolog-jarrohi",
        "Болалар стоматолог-жарроҳи",
    ),
    "orthodontics": _title("Orthodontist", "Ортодонт", "Ortodont", "Ортодонт"),
    "dental_implantology": _title(
        "Dental implantologist",
        "Дентальный имплантолог",
        "Dental implantolog",
        "Дентал имплантолог",
    ),
    "periodontology": _title("Periodontist", "Пародонтолог", "Parodontolog", "Пародонтолог"),
}

# Field names accepted as INPUT, never displayed. For the 28 original keys these
# are the en / uz / ru labels served until 2026-09-17 (plus the uz-Cyrl column
# the web table carried), so a client or stored value holding an old label
# still resolves; for the new keys, the field names in the same four languages.
_FIELD_NAMES: dict[str, tuple[str, ...]] = {
    "anesthesiology": (
        "Anesthesiology",
        "Anesteziologiya",
        "Анестезиология",
        "Anesthesiologist",
        "Анестезиолог",
        "Anesteziolog",
        "Анестезиология и реаниматология",
        "Анестезиология-реаниматология",
        "Анестезиология ва реаниматология",
        "Anesteziologiya va reanimatologiya",
        "Intensivist",
        "Реаниматолог",
        "Reanimatolog",
        "Реаниматология",
        "Reanimatologiya",
        "Интенсивная терапия",
        "Intensiv terapiya",
        "Интенсив терапия",
    ),
    "cardiology": ("Cardiology", "Kardiologiya", "Кардиология"),
    "dermatology": (
        "Dermatology",
        "Dermatologiya",
        "Дерматология",
        "Дерматовенерология",
        "Dermatovenerologiya",
        "Dermatologist",
    ),
    "emergency_medicine": (
        "Emergency medicine",
        "Shoshilinch tibbiy yordam",
        "Неотложная медицина",
        "Шошилинч тиббий ёрдам",
    ),
    "endocrinology": ("Endocrinology", "Endokrinologiya", "Эндокринология"),
    "family_medicine": (
        "Family medicine",
        "Oilaviy tibbiyot",
        "Семейная медицина",
        "Оилавий тиббиёт",
        "Общая врачебная практика",
    ),
    "gastroenterology": ("Gastroenterology", "Gastroenterologiya", "Гастроэнтерология"),
    "general_surgery": (
        "General surgery",
        "Umumiy jarrohlik",
        "Общая хирургия",
        "Умумий жарроҳлик",
    ),
    "geriatrics": ("Geriatrics", "Geriatriya", "Гериатрия"),
    "hematology": ("Hematology", "Gematologiya", "Гематология"),
    "immunology": ("Immunology", "Immunologiya", "Иммунология"),
    "infectious_disease": (
        "Infectious diseases",
        "Yuqumli kasalliklar",
        "Инфекционные болезни",
        "Юқумли касалликлар",
    ),
    "internal_medicine": ("Internal medicine", "Ichki kasalliklar", "Терапия", "Ички касалликлар"),
    "nephrology": ("Nephrology", "Nefrologiya", "Нефрология"),
    "neurology": ("Neurology", "Nevrologiya", "Неврология"),
    "obstetrics_gynecology": (
        "Obstetrics and gynecology",
        "Akusherlik va ginekologiya",
        "Акушерство и гинекология",
        "Акушерлик ва гинекология",
    ),
    "oncology": ("Oncology", "Onkologiya", "Онкология"),
    "ophthalmology": ("Ophthalmology", "Oftalmologiya", "Офтальмология"),
    "orthopedics": (
        "Orthopedics",
        "Ortopediya",
        "Ортопедия",
        "Травматология и ортопедия",
        "Travmatologiya va ortopediya",
        "Травматология ва ортопедия",
        "Травматолог-ортопед",
        "Travmatolog-ortoped",
    ),
    "otolaryngology": (
        "Otolaryngology (ENT)",
        "Otorinolaringologiya (LOR)",
        "Оториноларингология (ЛОР)",
        "Оториноларингология",
        "Otorinolaringologiya",
    ),
    "pain_medicine": (
        "Pain medicine",
        "Ogʻriqni davolash",
        "Лечение боли",
        "Оғриқни даволаш",
        "Pain medicine physician",
        "Врач по лечению боли",
        "Ogʻriqni davolash shifokori",
        "Оғриқни даволаш шифокори",
        "Альгология",
        "Algologiya",
    ),
    "pediatrics": ("Pediatrics", "Pediatriya", "Педиатрия"),
    "psychiatry": ("Psychiatry", "Psixiatriya", "Психиатрия"),
    "pulmonology": ("Pulmonology", "Pulmonologiya", "Пульмонология"),
    "radiology": (
        "Radiology",
        "Radiologiya",
        "Радиология",
        "Рентгенология",
        "Rentgenologiya",
        "Рентгенолог",
        "Rentgenolog",
        "Тиббий радиология",
        "Tibbiy radiologiya",
        "Медицинская радиология",
        "Лучевая диагностика",
        "Врач лучевой диагностики",
        "Ультразвуковая диагностика",
        "Врач ультразвуковой диагностики",
        "Врач УЗД",
    ),
    "rehabilitation": (
        "Rehabilitation medicine",
        "Reabilitatsiya",
        "Реабилитация",
        "Физическая и реабилитационная медицина",
    ),
    "rheumatology": ("Rheumatology", "Revmatologiya", "Ревматология"),
    "urology": ("Urology", "Urologiya", "Урология"),
    "allergology": ("Аллергология", "Allergologiya"),
    "cardiac_surgery": ("Кардиохирургия", "Kardioxirurgiya", "Сердечно-сосудистая хирургия"),
    "child_adolescent_psychiatry": (
        "Детская психиатрия",
        "Bolalar psixiatriyasi",
        "Болалар психиатрияси",
        "Детский психиатр",
        "Bolalar psixiatri",
        "Болалар психиатри",
        "Болалар ва ўсмирлар психиатрияси",
        "Bolalar va oʻsmirlar psixiatriyasi",
    ),
    "clinical_neurophysiology": (
        "Клиническая нейрофизиология",
        "Klinik neyrofiziologiya",
        "Клиник нейрофизиология",
    ),
    "clinical_pharmacology": (
        "Клиническая фармакология",
        "Klinik farmakologiya",
        "Клиник фармакология",
    ),
    "forensic_medicine": (
        "Судебно-медицинская экспертиза",
        "Судебная медицина",
        "Sud tibbiyoti",
        "Суд тиббиёти",
        "Суд-тиббий экспертиза",
        "Sud-tibbiy ekspertiza",
    ),
    "laboratory_medicine": (
        "Клиническая лабораторная диагностика",
        "Klinik laboratoriya diagnostikasi",
        "Клиник лаборатория диагностикаси",
    ),
    "medical_genetics": ("Медицинская генетика", "Генетика", "Tibbiy genetika", "Тиббий генетика"),
    "medical_microbiology": (
        "Медицинская микробиология",
        "Tibbiy mikrobiologiya",
        "Тиббий микробиология",
    ),
    "neonatology": ("Неонатология", "Neonatologiya"),
    "neurosurgery": ("Нейрохирургия", "Neyroxirurgiya", "Neyrojarrohlik"),
    "nuclear_medicine": (
        "Ядерная медицина",
        "Yadro tibbiyoti",
        "Ядро тиббиёти",
        "Yadro tibbiyoti shifokori",
        "Ядро тиббиёти шифокори",
        "Ядровий тиббиёт",
        "Yadroviy tibbiyot",
    ),
    "occupational_medicine": ("Профпатология", "Kasb kasalliklari", "Касб касалликлари"),
    "oral_maxillofacial_surgery": (
        "Челюстно-лицевая хирургия",
        "Yuz-jagʻ jarrohligi",
        "Юз-жағ жарроҳлиги",
        "Юз-жағ хирургияси",
        "Yuz-jagʻ xirurgiyasi",
    ),
    "palliative_medicine": ("Паллиативная медицина", "Palliativ tibbiyot", "Паллиатив тиббиёт"),
    "pathology": ("Патологическая анатомия", "Patologik anatomiya", "Патологик анатомия"),
    "pediatric_surgery": ("Детская хирургия", "Bolalar jarrohligi", "Болалар жарроҳлиги"),
    "phthisiology": ("Фтизиатрия", "Ftiziatriya"),
    "plastic_surgery": ("Пластическая хирургия", "Plastik jarrohlik", "Пластик жарроҳлик"),
    "public_health": (
        "Общественное здоровье и здравоохранение",
        "Jamoat salomatligi",
        "Жамоат саломатлиги",
        "Организация здравоохранения и общественное здоровье",
        "Соғлиқни сақлашни бошқариш ва жамоат соғлиғини сақлаш",
        "Sogʻliqni saqlashni boshqarish va jamoat sogʻligʻini saqlash",
    ),
    "radiation_oncology": (
        "Радиотерапия",
        "Radioterapiya",
        "Лучевая терапия",
        "Нур терапияси",
        "Nur terapiyasi",
    ),
    "sports_medicine": ("Спортивная медицина", "Sport tibbiyoti", "Спорт тиббиёти"),
    "thoracic_surgery": ("Торакальная хирургия", "Torakal jarrohlik", "Торакал жарроҳлик"),
    "transfusion_medicine": ("Трансфузиология", "Transfuziologiya"),
    "traumatology": ("Травматология", "Travmatologiya"),
    "vascular_surgery": ("Сосудистая хирургия", "Qon tomir jarrohligi", "Қон томир жарроҳлиги"),
    "physiotherapy": (
        "Физиотерапия",
        "Fizioterapiya",
        "Врач-физиотерапевт",
    ),
    "exercise_therapy": (
        "Exercise therapy",
        "Лечебная физкультура",
        "ЛФК",
        "Врач ЛФК",
        "Даволаш физкультураси",
        "Davolash fizkulturasi",
        "Лечебная физкультура и спортивная медицина",
    ),
    "psychotherapy": (
        "Психотерапия",
        "Psixoterapiya",
        "Тиббий психотерапия",
        "Tibbiy psixoterapiya",
    ),
    "medical_psychology": (
        "Медицинская психология",
        "Тиббий психология",
        "Tibbiy psixologiya",
    ),
    "narcology": (
        "Наркология",
        "Narkologiya",
        "Психиатрия-наркология",
        "Врач-нарколог",
    ),
    "pediatric_anesthesiology": (
        "Детская анестезиология и реаниматология",
        "Болалар анестезиологияси ва реаниматологияси",
        "Bolalar anesteziologiyasi va reanimatologiyasi",
    ),
    "pediatric_infectious_disease": (
        "Детские инфекционные болезни",
        "Болалар юқумли касалликлари",
        "Bolalar yuqumli kasalliklari",
    ),
    "pediatric_adolescent_gynecology": (
        "Гинекология детей и подростков",
        "Болалар ва ўсмир қизлар гинекологияси",
        "Bolalar va oʻsmir qizlar ginekologiyasi",
    ),
    "hygiene": (
        "Гигиена",
        "Gigiyena",
        "Общая гигиена",
    ),
    "child_adolescent_hygiene": (
        "Гигиена детей и подростков",
        "Болалар ва ўсмирлар гигиенаси",
        "Bolalar va oʻsmirlar gigiyenasi",
    ),
    "communal_hygiene": (
        "Коммунальная гигиена",
        "Коммунал гигиена",
        "Kommunal gigiyena",
    ),
    "occupational_hygiene": (
        "Гигиена труда",
        "Меҳнат гигиенаси",
        "Mehnat gigiyenasi",
    ),
    "nutritiology": (
        "Нутрициология",
        "Nutritsiologiya",
        "Гигиена питания",
        "Овқатланиш гигиенаси",
        "Ovqatlanish gigiyenasi",
    ),
    "epidemiology": (
        "Эпидемиология",
        "Epidemiologiya",
    ),
    "bacteriology": (
        "Бактериология",
        "Bakteriologiya",
    ),
    "virology": (
        "Вирусология",
        "Virusologiya",
    ),
    "environmental_health": (
        "Атроф муҳит ва инсон саломатлиги",
        "Atrof muhit va inson salomatligi",
        "Тиббий экология",
        "Tibbiy ekologiya",
    ),
    "dentistry": (
        "Стоматология",
        "Stomatologiya",
        "Стоматология общей практики",
        "Умумий стоматология",
        "Umumiy stomatologiya",
    ),
    "therapeutic_dentistry": (
        "Терапевтическая стоматология",
        "Стоматология терапевтическая",
        "Терапевтик стоматология",
        "Terapevtik stomatologiya",
    ),
    "prosthetic_dentistry": (
        "Ортопедическая стоматология",
        "Стоматология ортопедическая",
        "Ортопедик стоматология",
        "Ortopedik stomatologiya",
    ),
    "surgical_dentistry": (
        "Хирургическая стоматология",
        "Стоматология хирургическая",
        "Хирургик стоматология",
        "Xirurgik stomatologiya",
    ),
    "pediatric_dentistry": (
        "Детская стоматология",
        "Стоматология детская",
        "Болалар стоматологияси",
        "Bolalar stomatologiyasi",
    ),
    "pediatric_therapeutic_dentistry": (
        "Детская терапевтическая стоматология",
        "Болалар терапевтик стоматологияси",
        "Bolalar terapevtik stomatologiyasi",
    ),
    "pediatric_surgical_dentistry": (
        "Детская хирургическая стоматология",
        "Болалар хирургик стоматологияси",
        "Bolalar xirurgik stomatologiyasi",
    ),
    "orthodontics": (
        "Ортодонтия",
        "Ortodontiya",
    ),
    "dental_implantology": (
        "Дентальная имплантология",
        "Дентал имплантология",
        "Dental implantologiya",
    ),
    "periodontology": (
        "Пародонтология",
        "Парадонтология",
        "Parodontologiya",
    ),
}

# Pairs of keys that may list each other as a subspecialty although neither
# resolves to the other. Only a real combined qualification belongs here.
ALLIED_SPECIALTIES: dict[str, frozenset[str]] = {
    "orthopedics": frozenset({"traumatology"}),
    "traumatology": frozenset({"orthopedics"}),
}

# Keys no longer offered, and the key that replaced each. A stored profile may still
# hold one: it resolves, validates and is labelled as its successor.
RETIRED_SPECIALTY_KEYS: dict[str, str] = {
    # One regional qualification, "Анестезиология ва реаниматология" (Order 3303 item 2).
    "intensive_care_medicine": "anesthesiology",
}

_UZ = "UZ-3303 (Uzbekistan MoH order No. 6 of 12.05.2021, reg. 3303, annex 1 ed. 22.07.2023)"

# The Order 3303 entry each key corresponds to, in the order's own (Uzbek) wording.
# A key without one is sourced from UEMS / Order 700n only (see SPECIALTY_SOURCES).
REGIONAL_QUALIFICATION: dict[str, str] = {
    "obstetrics_gynecology": "1. Акушерлик ва гинекология",
    "anesthesiology": "2. Анестезиология ва реаниматология",
    "internal_medicine": "3. Терапия",
    "gastroenterology": "3. Терапия / Гастроэнтерология",
    "occupational_medicine": "3. Терапия / Касб касалликлари",
    "pulmonology": "3. Терапия / Пульмонология",
    "rheumatology": "3. Терапия / Ревматология",
    "clinical_pharmacology": "3. Терапия / Клиник фармакология",
    "hematology": "3. Терапия / Гематология ва трансфузиология",
    "transfusion_medicine": "3. Терапия / Гематология ва трансфузиология",
    "allergology": "3. Терапия / Аллергология ва клиник иммунология",
    "immunology": "3. Терапия / Аллергология ва клиник иммунология",
    "nephrology": "3. Терапия / Нефрология гемодиализ билан",
    "rehabilitation": "3. Терапия / Реабилитология (даволаш физкультураси, курортология, физиотерапия)",
    "physiotherapy": "3. Терапия / Реабилитология (даволаш физкультураси, курортология, физиотерапия)",
    "exercise_therapy": "3. Терапия / Даволаш физкультураси",
    "sports_medicine": "3. Терапия / Спорт тиббиёти",
    "cardiology": "4. Кардиология",
    "dermatology": "5. Дерматовенерология",
    "infectious_disease": "6. Юқумли касалликлар",
    "neurology": "7. Неврология",
    "medical_genetics": "7. Неврология / Тиббий генетика",
    "pathology": "8. Патологик анатомия",
    "psychiatry": "9. Психиатрия",
    "child_adolescent_psychiatry": "9. Психиатрия / Болалар ва ўсмирлар психиатрияси",
    "psychotherapy": "9. Психиатрия / Тиббий психотерапия",
    "medical_psychology": "10. Тиббий психология",
    "narcology": "11. Наркология",
    "radiology": "12. Тиббий радиология",
    "nuclear_medicine": "12. Тиббий радиология / Ядровий тиббиёт",
    "neurosurgery": "13. Нейрохирургия",
    "oncology": "14. Умумий онкология",
    "radiation_oncology": "14. Умумий онкология / Нур терапияси",
    "otolaryngology": "15. Оториноларингология",
    "ophthalmology": "16. Офтальмология",
    "forensic_medicine": "17. Суд-тиббий экспертиза",
    "orthopedics": "18. Травматология ва ортопедия",
    "traumatology": "18. Травматология ва ортопедия",
    "urology": "19. Урология",
    "phthisiology": "20. Фтизиатрия",
    "general_surgery": "21. Хирургия",
    "thoracic_surgery": "21. Хирургия / Торакал хирургия",
    "cardiac_surgery": "21. Хирургия / Кардиохирургия",
    "vascular_surgery": "21. Хирургия / Қон томирлар хирургияси",
    "plastic_surgery": "21. Хирургия / Пластик хирургия",
    "endocrinology": "22. Эндокринология",
    "emergency_medicine": "23. Шошилинч тиббий ёрдам",
    "public_health": "24. Соғлиқни сақлашни бошқариш ва жамоат соғлиғини сақлаш",
    "family_medicine": "I. Даволаш иши / Оилавий шифокорлик",
    "pediatrics": "25. Педиатрия",
    "neonatology": "26. Неонатология",
    "pediatric_anesthesiology": "27. Болалар анестезиологияси ва реаниматологияси",
    "pediatric_surgery": "28. Болалар хирургияси",
    "pediatric_infectious_disease": "29. Болалар юқумли касалликлари",
    "pediatric_adolescent_gynecology": "30. Болалар ва ўсмир қизлар гинекологияси",
    "hygiene": "32. Гигиена",
    "child_adolescent_hygiene": "33. Болалар ва ўсмирлар гигиенаси",
    "communal_hygiene": "34. Коммунал гигиена",
    "occupational_hygiene": "35. Меҳнат гигиенаси",
    "nutritiology": "36. Нутрициология (овқатланиш гигиенаси)",
    "epidemiology": "37. Эпидемиология",
    "bacteriology": "38. Бактериология",
    "virology": "39. Вирусология",
    "environmental_health": "40. Атроф муҳит ва инсон саломатлиги",
    "dentistry": "42. Стоматология",
    "therapeutic_dentistry": "43. Терапевтик стоматология",
    "prosthetic_dentistry": "44. Ортопедик стоматология",
    "surgical_dentistry": "45. Хирургик стоматология (оғиз бўшлиғи)",
    "oral_maxillofacial_surgery": "46. Юз-жағ хирургияси",
    "pediatric_dentistry": "IV. Стоматология / Болалар стоматологияси",
    "pediatric_therapeutic_dentistry": "48. Болалар терапевтик стоматологияси",
    "pediatric_surgical_dentistry": "49. Болалар хирургик стоматологияси",
    "orthodontics": "50. Ортодонтия",
    "dental_implantology": "51. Дентал имплантология",
    "periodontology": "52. Парадонтология",
    "laboratory_medicine": "53. Лаборатория иши / Клиник лаборатория диагностикаси",
    "medical_microbiology": "54. Бактериология ва вирусология",
}

# Keys that share one Order 3303 entry, and why each is still its own entry. Their
# titles differ in every language (tested).
SHARED_QUALIFICATIONS: dict[frozenset[str], str] = {
    frozenset({"orthopedics", "traumatology"}): (
        "Травматология ва ортопедия is one qualification, but doctors practise and are "
        "titled as either; ADD-SPEC-008 requires Traumatologist to be selectable, and "
        "the two keys are ALLIED so a travmatolog-ortoped records both."
    ),
    frozenset({"allergology", "immunology"}): (
        "Аллергология ва клиник иммунология is one entry in Order 3303, but UEMS keeps "
        "Allergology a section of its own and Order 700n separates the practitioner "
        "titles Аллерголог and Иммунолог; both keys are stored data."
    ),
    frozenset({"hematology", "transfusion_medicine"}): (
        "Гематология ва трансфузиология is one entry in Order 3303, but Order 700n lists "
        "Трансфузиология as its own specialty with the title Трансфузиолог, distinct "
        "from the clinical Гематолог; hematology is stored data."
    ),
    frozenset({"physiotherapy", "rehabilitation"}): (
        "Order 3303 groups физиотерапия under Реабилитология, but Order 700n lists "
        "Физиотерапия (physical-factor therapy) as its own specialty with the title "
        "Физиотерапевт, which the specialty review named as one doctors here hold."
    ),
}

_UEMS = "UEMS specialist section"

# Where each key comes from. Every key has one (tested).
SPECIALTY_SOURCES: dict[str, str] = {
    key: f"{_UZ}: {entry}" for key, entry in REGIONAL_QUALIFICATION.items()
}
SPECIALTY_SOURCES.update(
    {
        "geriatrics": f"{_UEMS} Geriatrics (not in Order 3303)",
        "pain_medicine": "UEMS MJC Pain medicine (not in Order 3303 or Order 700n)",
        "palliative_medicine": "UEMS MJC Palliative Care (not in Order 3303)",
        "clinical_neurophysiology": f"{_UEMS} Clinical neurophysiology (not in Order 3303)",
    }
)


# Word-stems that identify a parent domain inside a free-text subspecialty.
# There are hundreds of subspecialties worldwide and this table cannot list
# them; it does not need to. "paediatric interventional cardiology" contains
# "cardiol", so it inherits the cardiology domain — which is the point.
#
# THREE TIERS, and the tiering is load-bearing. A single longest-stem-wins list
# was written first and got five real cases wrong, because the longest match is
# not the most specific one:
#
#   "paediatric interventional cardiology" -> pediatrics   ("paediatr" 8 > "cardiol" 7)
#   "paediatric nephrology"                -> pediatrics
#   "paediatric dermatology"               -> pediatrics
#   "spine surgery"                        -> general_surgery ("surg" matched)
#   "electrophysiology"                    -> nothing at all
#
# A paediatric nephrologist reads nephrology. The DISCIPLINE outranks the
# age-group or setting modifier, and a generic operative word outranks nothing.
# Tier 1 is consulted first (longest match within the tier), then tier 2, then
# tier 3 — so "pediatrics" alone still resolves, while "paediatric nephrology"
# resolves to nephrology.
#
# RE-PARENTED ON 2026-09-17, when the new keys were added. Before -> after:
#   "neurosurgery"                    neurology          -> neurosurgery
#   "cardiothoracic/cardiac/cardiovascular surgery"  cardiology -> cardiac_surgery
#   "thoracic surgery"                pulmonology        -> thoracic_surgery
#                                     ("thoracic" alone stays pulmonology)
#   "allergology", "allergy"          immunology         -> allergology
#                                     ("allergy and immunology" stays immunology)
#   "sports medicine"                 orthopedics        -> sports_medicine
#   "traumatology"                    orthopedics        -> traumatology
#   "neonatology"                     pediatrics (tier 2) -> neonatology (tier 1)
#   "paediatric surgery"              pediatrics         -> pediatric_surgery
#   "paediatric intensive care"       pediatrics         -> pediatric_anesthesiology
#   "critical care", "intensivist"    (nothing)          -> anesthesiology
#   "radiation oncology"              oncology           -> radiation_oncology
#   "haematology and transfusion"     hematology         -> transfusion_medicine
#   "infectious disease epidemiology" infectious_disease -> epidemiology
#   "physiotherapy"                   rehabilitation     -> physiotherapy
#   "bacteriology" / "virology"       (nothing)          -> bacteriology / virology
#   "oral surgery"                    (nothing)          -> surgical_dentistry
#   "addiction psychiatry"            psychiatry         -> narcology
#   "paediatric anaesthesia"          anesthesiology     -> pediatric_anesthesiology
#   "paediatric infectious diseases"  infectious_disease -> pediatric_infectious_disease
#   "paediatric gynaecology"          obstetrics_gynecology -> pediatric_adolescent_gynecology
#   "pulmonary tuberculosis"          pulmonology        -> phthisiology
# A doctor who holds such a pair from before keeps validating: see
# `subspecialty_belongs_to`, which also accepts the pre-split parent.
_DISCIPLINE_STEMS: tuple[tuple[str, str], ...] = (
    ("cardiothoracic surg", "cardiac_surgery"),
    ("cardiovascular surg", "cardiac_surgery"),
    ("cardiac surg", "cardiac_surgery"),
    ("heart surg", "cardiac_surgery"),
    ("cardiothoracic", "cardiology"),
    ("cardiovascular", "cardiology"),
    ("electrophysiol", "cardiology"),
    ("cardiac", "cardiology"),
    ("cardiol", "cardiology"),
    ("thoracic surg", "thoracic_surgery"),
    ("vascular surg", "vascular_surgery"),
    ("neurosurg", "neurosurgery"),
    ("neuroradiol", "radiology"),
    ("neurophysiol", "clinical_neurophysiology"),
    ("electroencephalogra", "clinical_neurophysiology"),
    ("electromyogra", "clinical_neurophysiology"),
    ("cerebrovascular", "neurology"),
    ("epilep", "neurology"),
    ("neurol", "neurology"),
    ("orthop", "orthopedics"),
    ("traumatol", "traumatology"),
    ("arthroplast", "orthopedics"),
    ("spine", "orthopedics"),
    ("sports medic", "sports_medicine"),
    ("sport medic", "sports_medicine"),
    ("pulmon", "pulmonology"),
    ("respir", "pulmonology"),
    ("thoracic", "pulmonology"),
    ("phthisi", "phthisiology"),
    ("tubercul", "phthisiology"),
    ("rheumat", "rheumatology"),
    ("radiol", "radiology"),
    ("imaging", "radiology"),
    ("nuclear medic", "nuclear_medicine"),
    ("radionuclid", "nuclear_medicine"),
    ("radiation oncol", "radiation_oncology"),
    ("radiotherap", "radiation_oncology"),
    ("radiation therap", "radiation_oncology"),
    ("oncol", "oncology"),
    ("endocrin", "endocrinology"),
    ("diabet", "endocrinology"),
    ("thyroid", "endocrinology"),
    ("gastroenter", "gastroenterology"),
    ("hepatol", "gastroenterology"),
    ("endoscop", "gastroenterology"),
    ("nephrol", "nephrology"),
    ("dialysis", "nephrology"),
    ("urol", "urology"),
    ("child and adolescent psychiat", "child_adolescent_psychiatry"),
    ("child psychiat", "child_adolescent_psychiatry"),
    ("adolescent psychiat", "child_adolescent_psychiatry"),
    ("paediatric psychiat", "child_adolescent_psychiatry"),
    ("pediatric psychiat", "child_adolescent_psychiatry"),
    ("forensic psychiat", "psychiatry"),
    ("psychiat", "psychiatry"),
    ("obstetr", "obstetrics_gynecology"),
    ("gynaec", "obstetrics_gynecology"),
    ("gynec", "obstetrics_gynecology"),
    ("dermat", "dermatology"),
    ("ophthalm", "ophthalmology"),
    ("otorhinolaryng", "otolaryngology"),
    ("otolaryng", "otolaryngology"),
    ("maxillo", "oral_maxillofacial_surgery"),
    ("oral surg", "surgical_dentistry"),
    ("dental surg", "surgical_dentistry"),
    ("plastic surg", "plastic_surgery"),
    ("plastic and reconstructive", "plastic_surgery"),
    ("reconstructive surg", "plastic_surgery"),
    ("aesthetic surg", "plastic_surgery"),
    ("paediatric surg", "pediatric_surgery"),
    ("pediatric surg", "pediatric_surgery"),
    ("neonatal surg", "pediatric_surgery"),
    ("infectio", "infectious_disease"),
    ("microbiol", "medical_microbiology"),
    ("bacteriol", "bacteriology"),
    ("virolog", "virology"),
    ("haematol", "hematology"),
    ("hematol", "hematology"),
    ("transfusi", "transfusion_medicine"),
    ("blood bank", "transfusion_medicine"),
    ("immunol", "immunology"),
    ("allerg", "allergology"),
    ("genetic", "medical_genetics"),
    ("histopatholog", "pathology"),
    ("cytopatholog", "pathology"),
    ("surgical patholog", "pathology"),
    ("anatomic patholog", "pathology"),
    ("pathological anatom", "pathology"),
    ("pathologic anatom", "pathology"),
    ("clinical patholog", "laboratory_medicine"),
    ("laboratory medic", "laboratory_medicine"),
    ("laboratory diagn", "laboratory_medicine"),
    ("clinical biochem", "laboratory_medicine"),
    ("clinical chem", "laboratory_medicine"),
    ("pharmacol", "clinical_pharmacology"),
    ("forensic", "forensic_medicine"),
    ("legal medic", "forensic_medicine"),
    ("occupational medic", "occupational_medicine"),
    ("occupational health", "occupational_medicine"),
    ("public health", "public_health"),
    ("epidemiol", "epidemiology"),
    ("preventive medic", "public_health"),
    ("neonatal intensive", "neonatology"),
    ("neonat", "neonatology"),
    ("intensive care", "anesthesiology"),
    ("critical care", "anesthesiology"),
    ("intensiv", "anesthesiology"),
    ("reanimat", "anesthesiology"),
    ("paediatric anaesthesi", "pediatric_anesthesiology"),
    ("paediatric anesthesi", "pediatric_anesthesiology"),
    ("pediatric anaesthesi", "pediatric_anesthesiology"),
    ("pediatric anesthesi", "pediatric_anesthesiology"),
    ("paediatric intensive", "pediatric_anesthesiology"),
    ("pediatric intensive", "pediatric_anesthesiology"),
    ("paediatric critical care", "pediatric_anesthesiology"),
    ("pediatric critical care", "pediatric_anesthesiology"),
    ("paediatric infectio", "pediatric_infectious_disease"),
    ("pediatric infectio", "pediatric_infectious_disease"),
    ("paediatric gyn", "pediatric_adolescent_gynecology"),
    ("pediatric gyn", "pediatric_adolescent_gynecology"),
    ("adolescent gyn", "pediatric_adolescent_gynecology"),
    ("communal hygien", "communal_hygiene"),
    ("occupational hygien", "occupational_hygiene"),
    ("child hygien", "child_adolescent_hygiene"),
    ("adolescent hygien", "child_adolescent_hygiene"),
    ("school hygien", "child_adolescent_hygiene"),
    ("nutrition hygien", "nutritiology"),
    ("food hygien", "nutritiology"),
    ("nutritiolog", "nutritiology"),
    ("hygien", "hygiene"),
    ("environmental health", "environmental_health"),
    ("medical ecolog", "environmental_health"),
    ("psychotherap", "psychotherapy"),
    ("medical psycholog", "medical_psychology"),
    ("narcolog", "narcology"),
    ("addiction", "narcology"),
    ("exercise therap", "exercise_therapy"),
    ("kinesiotherap", "exercise_therapy"),
    ("orthodont", "orthodontics"),
    ("periodont", "periodontology"),
    ("parodont", "periodontology"),
    ("endodont", "therapeutic_dentistry"),
    ("restorative dent", "therapeutic_dentistry"),
    ("conservative dent", "therapeutic_dentistry"),
    ("prosthodont", "prosthetic_dentistry"),
    ("prosthetic dent", "prosthetic_dentistry"),
    ("implantolog", "dental_implantology"),
    ("dental implant", "dental_implantology"),
    ("paediatric dent", "pediatric_dentistry"),
    ("pediatric dent", "pediatric_dentistry"),
    ("pedodont", "pediatric_dentistry"),
    ("dentist", "dentistry"),
    # not a bare "dental": "accidental" and "incidental" contain it
    ("dental medic", "dentistry"),
    ("dental care", "dentistry"),
    ("stomatolog", "dentistry"),
    ("ultrasound", "radiology"),
    ("sonograph", "radiology"),
    ("algolog", "pain_medicine"),
    ("venereol", "dermatology"),
    ("palliat", "palliative_medicine"),
    ("hospice", "palliative_medicine"),
    ("emergen", "emergency_medicine"),
    ("anaesthesi", "anesthesiology"),
    ("anesthesi", "anesthesiology"),
    ("rehabilit", "rehabilitation"),
    ("physiatr", "rehabilitation"),
    ("physiother", "physiotherapy"),
    ("famil", "family_medicine"),
    ("internal", "internal_medicine"),
)

# Age-group / population modifiers. Only decide the domain when nothing in
# tier 1 does — "paediatrics" is paediatrics, "paediatric nephrology" is not.
# ("neonat" moved to tier 1 on 2026-09-17: neonatology is its own key.)
_MODIFIER_STEMS: tuple[tuple[str, str], ...] = (
    ("paediatr", "pediatrics"),
    ("pediatr", "pediatrics"),
    ("geriat", "geriatrics"),
    ("geronto", "geriatrics"),
)

# Last resort: a generic operative or symptom word that names a domain only
# when no discipline and no population term did.
_GENERIC_STEMS: tuple[tuple[str, str], ...] = (
    ("pain", "pain_medicine"),
    ("analgesi", "pain_medicine"),
    ("surg", "general_surgery"),
    ("operative", "general_surgery"),
)

_STEM_TIERS = (_DISCIPLINE_STEMS, _MODIFIER_STEMS, _GENERIC_STEMS)


# ── The resolution as it stood before 2026-09-17, frozen ─────────────────────
# Stored Doctor.subspecialties were validated against THIS table. It is kept,
# verbatim, only so `subspecialty_belongs_to` can go on accepting a pair it
# accepted then. It must never drive a feed, a label or a new key.
_LEGACY_KEYS = frozenset(
    {
        "anesthesiology", "cardiology", "dermatology", "emergency_medicine",
        "endocrinology", "family_medicine", "gastroenterology", "general_surgery",
        "geriatrics", "hematology", "immunology", "infectious_disease",
        "internal_medicine", "nephrology", "neurology", "obstetrics_gynecology",
        "oncology", "ophthalmology", "orthopedics", "otolaryngology",
        "pain_medicine", "pediatrics", "psychiatry", "pulmonology", "radiology",
        "rehabilitation", "rheumatology", "urology",
    }
)  # fmt: skip
_LEGACY_STEM_TIERS: tuple[tuple[tuple[str, str], ...], ...] = (
    (
        ("cardiothoracic", "cardiology"),
        ("cardiovascular", "cardiology"),
        ("electrophysiol", "cardiology"),
        ("cardiac", "cardiology"),
        ("cardiol", "cardiology"),
        ("neurosurg", "neurology"),
        ("neuroradiol", "radiology"),
        ("cerebrovascular", "neurology"),
        ("epilep", "neurology"),
        ("neurol", "neurology"),
        ("orthop", "orthopedics"),
        ("traumatol", "orthopedics"),
        ("arthroplast", "orthopedics"),
        ("spine", "orthopedics"),
        ("sports medicine", "orthopedics"),
        ("pulmon", "pulmonology"),
        ("respir", "pulmonology"),
        ("thoracic", "pulmonology"),
        ("rheumat", "rheumatology"),
        ("radiol", "radiology"),
        ("imaging", "radiology"),
        ("oncol", "oncology"),
        ("endocrin", "endocrinology"),
        ("diabet", "endocrinology"),
        ("thyroid", "endocrinology"),
        ("gastroenter", "gastroenterology"),
        ("hepatol", "gastroenterology"),
        ("endoscop", "gastroenterology"),
        ("nephrol", "nephrology"),
        ("dialysis", "nephrology"),
        ("urol", "urology"),
        ("psychiat", "psychiatry"),
        ("obstetr", "obstetrics_gynecology"),
        ("gynaec", "obstetrics_gynecology"),
        ("gynec", "obstetrics_gynecology"),
        ("dermat", "dermatology"),
        ("ophthalm", "ophthalmology"),
        ("otorhinolaryng", "otolaryngology"),
        ("otolaryng", "otolaryngology"),
        ("infectio", "infectious_disease"),
        ("haematol", "hematology"),
        ("hematol", "hematology"),
        ("immunol", "immunology"),
        ("allerg", "immunology"),
        ("emergen", "emergency_medicine"),
        ("anaesthesi", "anesthesiology"),
        ("anesthesi", "anesthesiology"),
        ("rehabilit", "rehabilitation"),
        ("physiatr", "rehabilitation"),
        ("physiother", "rehabilitation"),
        ("famil", "family_medicine"),
        ("internal", "internal_medicine"),
    ),
    (
        ("paediatr", "pediatrics"),
        ("pediatr", "pediatrics"),
        ("neonat", "pediatrics"),
        ("geriat", "geriatrics"),
        ("geronto", "geriatrics"),
    ),
    (
        ("pain", "pain_medicine"),
        ("analgesi", "pain_medicine"),
        ("surg", "general_surgery"),
        ("operative", "general_surgery"),
    ),
)


def _resolve(key: str, keys, tiers) -> str:
    if key in keys:
        return key
    hay = key.replace("_", " ")
    for tier in tiers:
        best_stem, matched = "", ""
        for stem, parent in tier:
            if stem in hay and len(stem) > len(best_stem):
                best_stem, matched = stem, parent
        if matched:
            return matched
    return ""


def parent_specialty(specialty: str | None) -> str:
    """Resolve any specialty or subspecialty to its parent domain key.

    Exact key or displayed/field name first; then discipline stems, then
    population modifiers, then generic operative words — longest match within
    each tier. This is what makes the rule apply to every subspecialty rather
    than only listed ones: "paediatric interventional cardiology" and "cardio"
    land on `cardiology`, "Нейрохирург" on `neurosurgery`.

    Returns "" when nothing matches, so callers can fall back honestly.
    """
    key = _normalise(specialty)
    if not key:
        return ""
    return _resolve(key, SPECIALTY_DOMAINS, _STEM_TIERS)


def subspecialty_belongs_to(subspecialty: str | None, specialty: str) -> bool:
    """May a doctor whose key is `specialty` declare `subspecialty`?

    Yes when it resolves to that key; when the two keys are allied
    (traumatology / orthopedics); or when the pre-2026-09-17 table resolved it
    to that key. The last clause is what keeps a neurologist who stored
    "neurosurgery", or an orthopaedist who stored "sports_medicine", valid on
    their next save now that those resolve to their own keys.
    """
    parent = parent_specialty(subspecialty)
    if not parent:
        return False
    if parent == specialty or parent in ALLIED_SPECIALTIES.get(specialty, ()):
        return True
    if specialty not in _LEGACY_KEYS:
        return False
    legacy = _resolve(_normalise(subspecialty, names=False), _LEGACY_KEYS, _LEGACY_STEM_TIERS)
    return legacy == specialty


def domain_terms(specialty: str | None) -> tuple[str, ...]:
    """Clinical domains a doctor of `specialty` should receive evidence about.

    Applies to ANY specialty or subspecialty: a known one uses its curated
    domain set, an unrecognised one inherits its parent's by word-stem, and a
    genuinely unknown one returns itself.

    It NEVER falls back to rehabilitation. That substitution is the defect this
    module exists to remove — a narrow-but-honest query beats a wrong one.
    """
    key = _normalise(specialty)
    if not key:
        return ()
    if key in SPECIALTY_DOMAINS:
        return SPECIALTY_DOMAINS[key]
    parent = parent_specialty(key)
    if parent:
        # Keep the doctor's own words first: a paediatric cardiologist should
        # rank paediatric cardiology above the general domain, not lose it.
        own = key.replace("_", " ")
        inherited = SPECIALTY_DOMAINS.get(parent, ())
        return (own,) + tuple(t for t in inherited if t != own)
    return (key.replace("_", " "),)


def society_terms(specialty: str | None) -> tuple[str, ...]:
    """Acknowledged guideline-issuing societies for `specialty` (may be empty).

    Subspecialties inherit their parent's societies, so a neuroradiologist gets
    the radiology bodies (ESR, RSNA, ASNR, ...) without a dedicated entry.
    """
    key = _normalise(specialty)
    direct = SPECIALTY_SOCIETIES.get(key)
    if direct:
        return direct
    return SPECIALTY_SOCIETIES.get(parent_specialty(key), ())


def combined_domain_terms(
    specialty: str | None, subspecialties: "list[str] | tuple[str, ...] | None" = None
) -> tuple[str, ...]:
    """Domains for a doctor's specialty PLUS every declared subspecialty.

    A doctor may hold more than one interest — `DoctorEBPreferences` has
    carried a `subspecialties` array all along, and the ingestion never read
    it, so a cardiologist who also declared electrophysiology got neither.

    The doctor's own words come first and order is preserved (with duplicates
    removed) so the most specific terms lead the PubMed OR-clause.
    """
    seen: dict[str, None] = {}
    for term in domain_terms(specialty):
        seen.setdefault(term, None)
    for sub in subspecialties or ():
        if not isinstance(sub, str) or not sub.strip():
            continue
        for term in domain_terms(sub):
            seen.setdefault(term, None)
    return tuple(seen)


def combined_society_terms(
    specialty: str | None, subspecialties: "list[str] | tuple[str, ...] | None" = None
) -> tuple[str, ...]:
    """Acknowledged societies across the specialty and its subspecialties."""
    seen: dict[str, None] = {}
    for code in society_terms(specialty):
        seen.setdefault(code, None)
    for sub in subspecialties or ():
        if not isinstance(sub, str) or not sub.strip():
            continue
        for code in society_terms(sub):
            seen.setdefault(code, None)
    return tuple(seen)


def combined_domain_query(
    specialty: str | None, subspecialties: "list[str] | tuple[str, ...] | None" = None
) -> str:
    """OR-joined condition clause across specialty + subspecialties."""
    terms = combined_domain_terms(specialty, subspecialties)
    return " OR ".join(f'"{t}"' for t in terms) if terms else ""


def domain_query(specialty: str | None) -> str:
    """OR-joined PubMed condition clause for the specialty's whole domain.

    Returns "" for an unknown/empty specialty so the caller can decide, rather
    than emitting a query that quietly means something else.
    """
    terms = domain_terms(specialty)
    if not terms:
        return ""
    return " OR ".join(f'"{t}"' for t in terms)


# Apostrophe look-alikes typed for the Uzbek oʻ / gʻ letters.
_OKINA_VARIANTS = str.maketrans({"'": "ʻ", "‘": "ʻ", "’": "ʻ", "`": "ʻ", "ʼ": "ʻ"})


def _clean_key(value: str | None) -> str:
    text = (value or "").strip().lower().translate(_OKINA_VARIANTS)
    return "_".join(text.replace("-", " ").replace("_", " ").split())


def _build_name_index() -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """Every displayed title and field name -> key, and every name claimed twice."""
    index: dict[str, str] = {}
    conflicts: list[tuple[str, str, str]] = []
    names = [(key, name) for key, labels in SPECIALTY_LABELS.items() for name in labels.values()]
    names += [(key, name) for key, fields in _FIELD_NAMES.items() for name in fields]
    # A retired key still names its successor, so a stored profile keeps resolving.
    names += [(successor, retired) for retired, successor in RETIRED_SPECIALTY_KEYS.items()]
    for key, name in names:
        clean = _clean_key(name)
        if clean in SPECIALTY_DOMAINS and clean != key:
            conflicts.append((clean, clean, key))
        existing = index.setdefault(clean, key)
        if existing != key:
            conflicts.append((clean, existing, key))
    return index, conflicts


# Tested to be empty: one name never points at two keys.
_NAME_INDEX, NAME_CONFLICTS = _build_name_index()


def _normalise(specialty: str | None, *, names: bool = True) -> str:
    clean = _clean_key(specialty)
    if not clean:
        return ""
    if names and clean in _NAME_INDEX:
        return _NAME_INDEX[clean]
    # Reuse the project's canonical alias table so "cardio" -> "cardiology"
    # here means the same thing it means everywhere else.
    try:
        from app.services.eb_ingestion_service import SPECIALTY_ALIASES

        clean = SPECIALTY_ALIASES.get(clean, clean)
    except Exception:  # pragma: no cover - import cycle safety only
        pass
    # A couple of spellings the alias table does not carry.
    return {
        "obgyn": "obstetrics_gynecology",
        "ob_gyn": "obstetrics_gynecology",
        "gynecology": "obstetrics_gynecology",
        "obstetrics": "obstetrics_gynecology",
        "ent": "otolaryngology",
        "id": "infectious_disease",
        "gi": "gastroenterology",
        "heme": "hematology",
        "onc": "oncology",
        "rads": "radiology",
        "psych": "psychiatry",
        "peds": "pediatrics",
    }.get(clean, clean)
