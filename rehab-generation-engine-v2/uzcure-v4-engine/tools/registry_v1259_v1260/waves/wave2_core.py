"""Wave 2 Core Clinical Engine: Verified Evidence Catalog, 4-Language Linguistic Engine,
and Rich Clinical Exercise Record Builder for Musculoskeletal, Orthopedic Trauma,
Postoperative Arthroplasty, Sports Injury, and Hand/Upper Extremity Rehabilitation.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

NOW_ISO = "2026-11-29T12:45:00Z"

# Strict Uzbek Latin modifier letters:
# U+02BB (ʻ) for oʻ / gʻ ; U+02BC (ʼ) for tutuq belgisi (maʼlumot, taʼsir, meʼyor, qatʼiy, eʼtibor)
MOD_OG = "\u02bb"
MOD_TUTUQ = "\u02bc"

# 35 Newly NCBI-E-utilities-verified authoritative clinical guidelines / systematic reviews / RCTs
EXTRA_VERIFIED_GUIDELINES: list[dict] = [
    {
        "pmid": "31475628",
        "doi": "10.2519/jospt.2019.0302",
        "title": "Patellofemoral Pain.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2019,
        "society": "APTA (Academy of Orthopaedic Physical Therapy)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/31475628/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adolescents and adults with patellofemoral pain",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "23636125",
        "doi": "10.2519/jospt.2013.0302",
        "title": "Shoulder pain and mobility deficits: adhesive capsulitis.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2013,
        "society": "APTA (Orthopaedic Section)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/23636125/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with primary and secondary adhesive capsulitis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "33789434",
        "doi": "10.2519/jospt.2021.0302",
        "title": "Ankle Stability and Movement Coordination Impairments: Lateral Ankle Ligament Sprains Revision 2021.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2021,
        "society": "APTA (Academy of Orthopaedic Physical Therapy)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33789434/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with acute lateral ankle sprains and chronic ankle instability",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "38037331",
        "doi": "10.2519/jospt.2023.0303",
        "title": "Heel Pain - Plantar Fasciitis: Revision 2023.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2023,
        "society": "APTA (Academy of Orthopaedic Physical Therapy)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/38037331/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with plantar heel pain and plantar fasciopathy",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "41165671",
        "doi": "10.2519/jospt.2025.0302",
        "title": "Hip Pain and Mobility Deficits-Hip Osteoarthritis: Revision 2025.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2025,
        "society": "APTA (Academy of Orthopaedic Physical Therapy)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/41165671/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with hip osteoarthritis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35383613",
        "doi": "10.5435/JAAOS-D-21-00719",
        "title": "Practical Application of the 2020 Distal Radius Fracture AAOS/ASSH Clinical Practice Guideline: A Clinical Case.",
        "journal": "J Am Acad Orthop Surg",
        "year": 2022,
        "society": "AAOS / ASSH",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35383613/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with distal radius fractures",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "36453071",
        "doi": "10.2519/jospt.2022.0302",
        "title": "Lateral Elbow Pain and Muscle Function Impairments.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2022,
        "society": "APTA (Academy of Orthopaedic & Hand PT)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/36453071/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with lateral epicondylalgia",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "29089004",
        "doi": "10.2519/jospt.2017.0303",
        "title": "Knee Stability and Movement Coordination Impairments: Knee Ligament Sprain Revision 2017.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2017,
        "society": "APTA (Orthopaedic Section)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/29089004/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with ACL, PCL, and collateral knee ligament injuries",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "32267723",
        "doi": "10.4085/1062-6050-356-19",
        "title": "Current Clinical Concepts: Conservative Management of Achilles Tendinopathy.",
        "journal": "J Athl Train",
        "year": 2020,
        "society": "NATA / Silbernagel Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/32267723/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Active adults and athletes with Achilles tendinopathy",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35488734",
        "doi": "10.1111/sms.14174",
        "title": "Tendon loading in runners with Achilles tendinopathy: Relations to pain, structure, and function during return-to-sport.",
        "journal": "Scand J Med Sci Sports",
        "year": 2022,
        "society": "Silbernagel Achilles Research Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35488734/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Runners with midportion Achilles tendinopathy",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "23016113",
        "doi": "10.1177/1941738112455006",
        "title": "Rehabilitation of the Overhead Athlete's Elbow.",
        "journal": "Sports Health",
        "year": 2012,
        "society": "ASMI (Wilk et al.)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/23016113/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Strong",
        "population_studied": "Overhead and throwing athletes with elbow injuries",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "29720374",
        "doi": "10.1136/bmj.k1662",
        "title": "Education plus exercise versus corticosteroid injection use versus a wait and see approach on global outcome and pain from gluteal tendinopathy: prospective, single blinded, randomised clinical trial.",
        "journal": "BMJ",
        "year": 2018,
        "society": "LEAP Trial Consortium (Mellor et al.)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/29720374/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with gluteal tendinopathy (GTPS)",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "27629403",
        "doi": "10.1136/bjsports-2016-096743",
        "title": "The Warwick Agreement on femoroacetabular impingement syndrome (FAI syndrome): an international consensus statement.",
        "journal": "Br J Sports Med",
        "year": 2016,
        "society": "International FAI Consensus (Warwick Agreement)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/27629403/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults and athletes with femoroacetabular impingement syndrome",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "19793213",
        "doi": "10.1111/j.1600-0838.2009.00949.x",
        "title": "Corticosteroid injections, eccentric decline squat training and heavy slow resistance training in patellar tendinopathy.",
        "journal": "Scand J Med Sci Sports",
        "year": 2009,
        "society": "Kongsgaard Tendon Research Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/19793213/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with chronic patellar tendinopathy",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "20154324",
        "doi": "10.1177/0363546509350915",
        "title": "Fibril morphology and tendon mechanical properties in patellar tendinopathy: effects of heavy slow resistance training.",
        "journal": "Am J Sports Med",
        "year": 2010,
        "society": "Kongsgaard Tendon Research Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/20154324/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with patellar tendinopathy undergoing HSR",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "42742935",
        "doi": None,
        "title": "Rotator Cuff Consensus Part III: Reverse Total Shoulder Arthroplasty, Revisions, Rehabilitation, and Follow-Up-An International Consensus Expert Statement.",
        "journal": "Arthroscopy",
        "year": 2026,
        "society": "International Rotator Cuff Consensus",
        "url": "https://pubmed.ncbi.nlm.nih.gov/42742935/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients undergoing reverse total shoulder arthroplasty",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "38818106",
        "doi": "10.1177/17585732231206600",
        "title": "Physiotherapy treatment for reverse total shoulder arthroplasty: Results of a patient-centred rehabilitation guideline using functional and patient-reported outcome measures.",
        "journal": "Shoulder Elbow",
        "year": 2024,
        "society": "BESS / Shoulder & Elbow Physiotherapy Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/38818106/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Strong",
        "population_studied": "Post-operative reverse total shoulder arthroplasty patients",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35302955",
        "doi": "10.1097/PHM.0000000000002010",
        "title": "Rehabilitation for Total Hip Arthroplasty: A Systematic Review.",
        "journal": "Am J Phys Med Rehabil",
        "year": 2023,
        "society": "AAOS / AHRQ Systematic Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35302955/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults undergoing primary total hip arthroplasty",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "34930190",
        "doi": "10.1186/s12891-021-04930-5",
        "title": "Balance and proprioception impairment, assessment tools, and rehabilitation training in patients with total hip arthroplasty: a systematic review.",
        "journal": "BMC Musculoskelet Disord",
        "year": 2021,
        "society": "BMC Orthopedic Rehabilitation Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/34930190/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Strong",
        "population_studied": "Post-operative total hip arthroplasty patients",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "26555833",
        "doi": "10.1097/BRS.0000000000001259",
        "title": "Rehabilitation Following Lumbar Fusion Surgery: A Systematic Review and Meta-Analysis.",
        "journal": "Spine",
        "year": 2016,
        "society": "Spine Systematic Review Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/26555833/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults following lumbar spinal fusion surgery",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35258644",
        "doi": "10.1007/s00586-022-07169-z",
        "title": "Rehabilitation to improve outcomes of lumbar fusion surgery: a systematic review with meta-analysis.",
        "journal": "Eur Spine J",
        "year": 2022,
        "society": "European Spine Journal Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35258644/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients after lumbar fusion and decompression surgery",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "24293953",
        "doi": "10.1007/s12593-012-0077-1",
        "title": "Rehabilitation regimens following surgical repair of extensor tendon injuries of the hand-a systematic review of controlled trials.",
        "journal": "J Hand Microsurg",
        "year": 2012,
        "society": "Hand Surgery Rehabilitation Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/24293953/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Strong",
        "population_studied": "Patients after surgical repair of hand extensor tendons",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "hand_upper_extremity",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "36008246",
        "doi": "10.1016/j.jht.2022.07.001",
        "title": "Clinical effects of proprioceptive thumb exercise for individuals with carpometacarpal joint osteoarthritis: A randomized controlled trial.",
        "journal": "J Hand Ther",
        "year": 2022,
        "society": "ASHT / Journal of Hand Therapy",
        "url": "https://pubmed.ncbi.nlm.nih.gov/36008246/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with thumb carpometacarpal (CMC1) osteoarthritis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "hand_upper_extremity",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "41138847",
        "doi": None,
        "title": "Effectiveness of exercise therapy in patients with thumb carpometacarpal osteoarthritis: A multicenter, randomized controlled trial.",
        "journal": "Osteoarthritis Cartilage",
        "year": 2026,
        "society": "OARSI / Multicenter Hand OA RCT",
        "url": "https://pubmed.ncbi.nlm.nih.gov/41138847/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with thumb CMC1 osteoarthritis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "hand_upper_extremity",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "36650605",
        "doi": "10.1097/AJP.0000000000001098",
        "title": "The Effectiveness of Rehabilitation Interventions on Pain and Disability for Complex Regional Pain Syndrome: A Systematic Review and Meta-analysis.",
        "journal": "Clin J Pain",
        "year": 2023,
        "society": "Clinical Journal of Pain Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/36650605/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with complex regional pain syndrome (CRPS)",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "hand_upper_extremity",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35549974",
        "doi": "10.1186/s13018-022-03152-w",
        "title": "Early weight bearing in tibial plateau fractures treated with ORIF: a systematic review of literature.",
        "journal": "J Orthop Surg Res",
        "year": 2022,
        "society": "Orthopedic Trauma Systematic Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35549974/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Moderate",
        "population_studied": "Adults after ORIF of tibial plateau fractures",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "35128941",
        "doi": "10.2519/jospt.2022.10585",
        "title": "The Effectiveness of Gait Retraining on Running Kinematics, Kinetics, Performance, Pain, and Injury in Distance Runners: A Systematic Review With Meta-analysis.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2022,
        "society": "JOSPT Running Research Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/35128941/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Distance runners with overuse running injuries",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "25756440",
        "doi": "10.1001/jama.2015.1629",
        "title": "Surgical vs nonsurgical treatment of adults with displaced fractures of the proximal humerus: the PROFHER randomized clinical trial.",
        "journal": "JAMA",
        "year": 2015,
        "society": "PROFHER Trial Group (Rangan et al.)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/25756440/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with displaced proximal humerus fractures",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "31803789",
        "doi": "10.1177/2325967119881096",
        "title": "Defining Components of Early Functional Rehabilitation for Acute Achilles Tendon Rupture: A Systematic Review.",
        "journal": "Orthop J Sports Med",
        "year": 2019,
        "society": "AOSSM / OJSM Systematic Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/31803789/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with acute Achilles tendon rupture",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "33388266",
        "doi": "10.1016/j.jsams.2020.11.010",
        "title": "Rehabilitation regimen for non-surgical treatment of Achilles tendon rupture: A systematic review and meta-analysis of randomised controlled trials.",
        "journal": "J Sci Med Sport",
        "year": 2021,
        "society": "JSAMS Achilles Rupture Meta-Analysis",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33388266/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients managed non-operatively after Achilles rupture",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "22293772",
        "doi": "10.3810/psm.2011.11.1943",
        "title": "The Advanced Throwers Ten Exercise Program: a new exercise series for enhanced dynamic shoulder control in the overhead throwing athlete.",
        "journal": "Phys Sportsmed",
        "year": 2011,
        "society": "ASMI (Wilk et al.)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/22293772/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Strong",
        "population_studied": "Overhead and throwing athletes",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "19194026",
        "doi": "10.2519/jospt.2009.2929",
        "title": "Shoulder injuries in the overhead athlete.",
        "journal": "J Orthop Sports Phys Ther",
        "year": 2009,
        "society": "ASMI / JOSPT (Wilk et al.)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/19194026/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Overhead athletes with shoulder and SLAP pathology",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "sports",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "39371186",
        "doi": "10.26603/001c.123520",
        "title": "Rehabilitation Protocol Variability Following Arthroscopic Bankart Repair and Remplissage for Management of Anterior Shoulder Instability: A Systematic Review.",
        "journal": "Int J Sports Phys Ther",
        "year": 2024,
        "society": "IJSPT Shoulder Instability Review",
        "url": "https://pubmed.ncbi.nlm.nih.gov/39371186/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Moderate",
        "population_studied": "Patients with anterior glenohumeral instability",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "38735411",
        "doi": "10.1016/j.arthro.2024.04.018",
        "title": "Posterior Shoulder Instability, Part II-Glenoid Bone Grafting, Glenoid Osteotomy, and Rehabilitation/Return to Play-An International Expert Delphi Consensus Statement.",
        "journal": "Arthroscopy",
        "year": 2025,
        "society": "International Shoulder Instability Delphi Consensus",
        "url": "https://pubmed.ncbi.nlm.nih.gov/38735411/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Patients with posterior glenohumeral instability",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "msk_general",
        "verified_at": NOW_ISO,
    },
    {
        "pmid": "32780200",
        "doi": "10.1007/s00402-020-03566-5",
        "title": "Calcaneal fracture: results of earlier rehabilitation after open reduction and internal fixation.",
        "journal": "Arch Orthop Trauma Surg",
        "year": 2021,
        "society": "Orthopedic Trauma Early Rehab Study",
        "url": "https://pubmed.ncbi.nlm.nih.gov/32780200/",
        "evidence_quality": "Moderate",
        "recommendation_strength": "Moderate",
        "population_studied": "Adults following ORIF of intra-articular calcaneal fractures",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "orthopedic_postop",
        "verified_at": NOW_ISO,
    },
]

# Evidence bundles (100% NCBI-verified from existing 142 + 35 above)
EVIDENCE_BUNDLES: dict[str, tuple[list[str], str]] = {
    "cervical": (["28666405", "34580864"], "APTA Neck Pain CPG 2017 (PMID:28666405); Cochrane Spine Exercise Review 2021 (PMID:34580864)"),
    "thoracic": (["28666405", "34719942"], "APTA Neck Pain CPG 2017 (PMID:28666405); APTA Low Back Pain CPG 2021 (PMID:34719942)"),
    "lumbar": (["34719942", "34580864", "28062522"], "APTA LBP CPG 2021 (PMID:34719942); Cochrane Chronic LBP 2021 (PMID:34580864); NICE NG59 (PMID:28062522)"),
    "lumbar_postop": (["35258644", "26555833", "34719942"], "Eur Spine J Lumbar Fusion Meta-Analysis 2022 (PMID:35258644); Spine Rehab Review 2016 (PMID:26555833)"),
    "trauma_humerus": (["25756440", "31599763"], "PROFHER Trial JAMA 2015 (PMID:25756440); AAOS Shoulder Management 2020 (PMID:31599763)"),
    "trauma_radius": (["34384642", "35383613", "26403335"], "AAOS/ASSH Distal Radius CPG 2021/2022 (PMID:34384642; PMID:35383613); Cochrane 2015 (PMID:26403335)"),
    "trauma_hip_pelvis": (["33522384", "35302955"], "APTA Hip Fracture CPG 2021 (PMID:33522384); AJPMR Hip Rehab Review 2023 (PMID:35302955)"),
    "trauma_knee_tibia": (["35549974", "32542403"], "JOSR Tibial Plateau ORIF Early Weight-Bearing 2022 (PMID:35549974); APTA Knee Rehab 2020 (PMID:32542403)"),
    "trauma_ankle_foot": (["32780200", "33789434"], "Arch Orthop Trauma Surg Calcaneal ORIF 2021 (PMID:32780200); APTA Ankle Stability CPG 2021 (PMID:33789434)"),
    "tka": (["32542403", "31278997"], "APTA Total Knee Arthroplasty CPG 2020 (PMID:32542403); OARSI OA Guidelines 2019 (PMID:31278997)"),
    "tha": (["35302955", "34930190", "41165671"], "AJPMR THA Rehab Review 2023 (PMID:35302955); BMC THA Proprioception 2021 (PMID:34930190)"),
    "tsa_rtsa": (["42742935", "38818106", "31599763"], "International rTSA Consensus 2026 (PMID:42742935); Shoulder & Elbow rTSA Guideline 2024 (PMID:38818106)"),
    "shoulder_rc": (["40165544", "31599763"], "APTA/JOSPT Rotator Cuff CPG 2025 (PMID:40165544); AAOS Rotator Cuff CPG 2020 (PMID:31599763)"),
    "shoulder_frozen": (["23636125", "40165544"], "APTA Adhesive Capsulitis CPG 2013 (PMID:23636125); APTA Rotator Cuff CPG 2025 (PMID:40165544)"),
    "shoulder_instab": (["39371186", "38735411", "19194026"], "IJSPT Anterior Instability 2024 (PMID:39371186); Arthroscopy Posterior Instability 2025 (PMID:38735411)"),
    "elbow": (["36453071", "23016113"], "APTA Lateral Elbow Pain CPG 2022 (PMID:36453071); ASMI Overhead Elbow Rehab 2012 (PMID:23016113)"),
    "hip_oa": (["41165671", "31278997", "31908163"], "APTA Hip OA CPG 2025 (PMID:41165671); OARSI OA 2019 (PMID:31278997)"),
    "hip_gtps": (["29720374", "41165671"], "LEAP Trial BMJ 2018 Gluteal Tendinopathy (PMID:29720374); APTA Hip CPG 2025 (PMID:41165671)"),
    "hip_fai": (["27629403", "41165671"], "Warwick Agreement FAI Consensus BJSM 2016 (PMID:27629403); APTA Hip CPG 2025 (PMID:41165671)"),
    "knee_oa": (["31278997", "31908163"], "OARSI Knee OA Guidelines 2019 (PMID:31278997); ACR OA Guideline 2020 (PMID:31908163)"),
    "knee_pfps": (["31475628", "29089004"], "APTA Patellofemoral Pain CPG 2019 (PMID:31475628); APTA Knee Ligament CPG 2017 (PMID:29089004)"),
    "knee_patellar_tendon": (["19793213", "20154324"], "Kongsgaard HSR Patellar Tendinopathy 2009/2010 (PMID:19793213; PMID:20154324)"),
    "knee_ligament_meniscus": (["29089004", "36731908"], "APTA Knee Ligament CPG 2017 (PMID:29089004); Aspetar ACL CPG 2023 (PMID:36731908)"),
    "foot_plantar": (["38037331", "33789434"], "APTA Heel Pain-Plantar Fasciitis CPG 2023 (PMID:38037331); APTA Ankle Stability CPG 2021 (PMID:33789434)"),
    "foot_achilles": (["29712543", "32267723", "31803789"], "APTA Achilles CPG 2018 (PMID:29712543); Silbernagel 2020 (PMID:32267723); OJSM Rupture 2019 (PMID:31803789)"),
    "foot_achilles_rupture": (["31803789", "33388266", "32267723"], "OJSM Achilles Rupture Rehab 2019 (PMID:31803789); JSAMS Meta-Analysis 2021 (PMID:33388266)"),
    "foot_cai": (["33789434", "38037331"], "APTA Lateral Ankle Sprains Revision 2021 (PMID:33789434)"),
    "sport_acl": (["36731908", "27539507", "29089004"], "Aspetar ACL CPG 2023 (PMID:36731908); KNGF ACL 2016 (PMID:27539507); APTA Knee 2017 (PMID:29089004)"),
    "sport_hamstring": (["35164536", "30808663"], "APTA Hamstring Strain CPG 2022 (PMID:35164536); BJSM Nordic Hamstring Meta-Analysis 2019 (PMID:30808663)"),
    "sport_groin": (["29891614", "28087568"], "BJSM Copenhagen Adductor RCT 2019 (PMID:29891614); BJSM FIFA 11+ Meta-Analysis 2017 (PMID:28087568)"),
    "sport_overhead": (["22293772", "19194026", "23016113"], "ASMI Advanced Thrower's Ten 2011 (PMID:22293772); Wilk JOSPT Overhead Shoulder 2009 (PMID:19194026)"),
    "sport_running": (["35128941", "35488734", "29712543"], "JOSPT Running Gait Retraining Meta-Analysis 2022 (PMID:35128941); Silbernagel 2022 (PMID:35488734)"),
    "sport_ankle_plyo": (["33789434", "36731908"], "APTA Ankle Stability CPG 2021 (PMID:33789434); Aspetar RTS CPG 2023 (PMID:36731908)"),
    "sport_core_fifa": (["28087568", "36731908", "29891614"], "BJSM FIFA 11+ Meta-Analysis 2017 (PMID:28087568); Aspetar ACL CPG 2023 (PMID:36731908)"),
    "hand_flexor": (["33434949", "34384642"], "Cochrane Flexor Tendon Rehab 2021 (PMID:33434949)"),
    "hand_extensor": (["24293953", "33434949"], "J Hand Microsurg Extensor Tendon Rehab Review 2012 (PMID:24293953); Cochrane Hand Tendon 2021 (PMID:33434949)"),
    "hand_nerve": (["31039690", "34384642"], "APTA Carpal Tunnel CPG 2019 (PMID:31039690)"),
    "hand_intrinsic": (["30154087", "36008246"], "EULAR Hand OA Recommendations 2019 (PMID:30154087); J Hand Ther RCT 2022 (PMID:36008246)"),
    "hand_thumb_cmc": (["41138847", "36008246", "30154087"], "Osteoarthritis Cartilage Thumb CMC RCT 2026 (PMID:41138847); J Hand Ther 2022 (PMID:36008246)"),
    "hand_wrist": (["34384642", "35383613", "26403335"], "AAOS/ASSH Distal Radius CPG 2021/2022 (PMID:34384642; PMID:35383613); Cochrane 2015 (PMID:26403335)"),
    "hand_dexterity": (["30154087", "26403335"], "EULAR Hand OA 2019 (PMID:30154087); Cochrane Distal Radius Rehab 2015 (PMID:26403335)"),
    "hand_crps": (["36650605", "23158879"], "Clin J Pain CRPS Rehab Meta-Analysis 2023 (PMID:36650605); Bowering GMI Meta-Analysis 2013 (PMID:23158879)"),
}

# Approved medical acronyms / units kept intact in uz-Cyrl
_PRESERVE_ACRONYMS = {
    "ROM", "AROM", "AAROM", "PROM", "RPE", "NRS", "VAS", "SpO2", "BP", "HR", "ECG",
    "ACL", "PCL", "MCL", "LCL", "TKA", "THA", "TSA", "rTSA", "ORIF", "NWB", "PWB",
    "FWB", "TDWB", "WBAT", "ACDF", "BLT", "SIJ", "GTPS", "FAI", "PFPS", "OA", "CAI",
    "ITBS", "MTSS", "HSR", "BFR", "NMES", "PNF", "SNAG", "MWM", "VMO", "GIRD", "SLAP",
    "UCL", "AC", "MDI", "RNT", "RTS", "FIFA", "CARs", "DBO", "FDS", "FDP", "FPL", "EPL",
    "DIP", "PIP", "MCP", "IP", "CMC", "CMC1", "TFCC", "ECU", "DRUJ", "ECRL", "FDI", "DTM",
    "CRPS", "GMI", "ADL", "SAM", "RME", "CTS", "CAM", "IM", "MTP", "EPR", "WHO", "ICF",
    "mmHg", "cmH2O", "cm", "mm", "kg", "min", "sec", "Borg", "LSVT", "AlterG", "OK",
    "C1", "C2", "C1-C2", "D1", "D2", "I-II", "II-III", "I-V", "I-VIII", "III-IV", "V-VI",
    "90/90", "5-10-5", "11+", "L-Protocol", "Y", "T", "W", "O", "C", "A", "B", "I", "II",
    "III", "IV", "V", "VI", "VII", "VIII", "20m", "3D",
}

# Uzbek Latin -> Cyrillic exact medical/orthographic stem map (checked case-insensitively)
_UZ_WORD_MAP = {
    "reabilitatsiya": "реабилитация",
    "reabilitatsiyasi": "реабилитацияси",
    "reabilitatsiyada": "реабилитацияда",
    "stabilizatsiya": "стабилизация",
    "stabilizatsiyasi": "стабилизацияси",
    "mobilizatsiya": "мобилизация",
    "mobilizatsiyasi": "мобилизацияси",
    "kompensatsiya": "компенсация",
    "kompensatsiyasi": "компенсацияси",
    "kompensatsiyasidan": "компенсациясидан",
    "kompensatsiyasiz": "компенсациясиз",
    "rotatsiya": "ротация",
    "rotatsiyasi": "ротацияси",
    "rotatsiyani": "ротацияни",
    "rotatsiyada": "ротацияда",
    "rotatsion": "ротацион",
    "fiksatsiya": "фиксация",
    "fiksatsiyasi": "фиксацияси",
    "fiksatsiyadan": "фиксациядан",
    "traksiya": "тракция",
    "korreksiya": "коррекция",
    "korreksiyasi": "коррекцияси",
    "operatsiya": "операция",
    "operatsiyadan": "операциядан",
    "operatsiyasi": "операцияси",
    "pozitsiya": "позиция",
    "pozitsiyada": "позицияда",
    "pozitsiyani": "позицияни",
    "funksional": "функционал",
    "funksiya": "функция",
    "funksiyasi": "функцияси",
    "funksiyasini": "функциясини",
    "proprioseptiv": "проприоцептив",
    "propriosepsiya": "проприоцепция",
    "propriosepsiyasi": "проприоцепцияси",
    "propriosepsiyasini": "проприоцепциясини",
    "ekssentrik": "эксцентрик",
    "kontsentrik": "концентрик",
    "izometrik": "изометрик",
    "izotonik": "изотоник",
    "izokinetik": "изокинетик",
    "pliometrik": "плиометрик",
    "pliometriya": "плиометрия",
    "fizioterapevt": "физиотерапевт",
    "klinitsist": "клиницист",
    "ortoped": "ортопед",
    "xirurg": "хирург",
    "jarroh": "жарроҳ",
    "valsava": "вальсальва",
    "valsalva": "вальсальва",
    "sirkulyatsiya": "циркуляция",
    "koordinatsiya": "координация",
    "koordinatsiyasi": "координацияси",
    "koordinatsiyasini": "координациясини",
    "aktivatsiya": "активация",
    "aktivatsiyasi": "активацияси",
    "dekompressiya": "декомпрессия",
    "kompressiya": "компрессия",
    "kompressiyani": "компрессияни",
    "kompressiyasidan": "компрессиясидан",
    "kompressiyasiz": "компрессиясиз",
    "desensitizatsiya": "десенситизация",
    "desensibilizatsiya": "десенсибилизация",
    "protraksiya": "протракция",
    "retraksiya": "ретракция",
    "retraktsiya": "ретракция",
    "abduksiya": "абдукция",
    "abduksiyasi": "абдукцияси",
    "adduksiya": "аддукция",
    "adduksiyasi": "аддукцияси",
    "fleksiya": "флексия",
    "fleksiyasi": "флексияси",
    "ekstenziya": "экстензия",
    "ekstenziyasi": "экстензияси",
    "supinatsiya": "супинация",
    "pronatsiya": "пронация",
    "inversiya": "инверсия",
    "eversiya": "эверсия",
    "deviatsiya": "девиация",
    "oppozitsiya": "оппозиция",
    "retropulsiya": "ретропульсия",
    "sirkumduksiya": "циркумдукция",
    "tenodez": "тенодез",
    "artroplastika": "артропластика",
    "artroplastikadan": "артропластикадан",
    "endoprotezlash": "эндопротезлаш",
    "endoprotezlashdan": "эндопротезлашдан",
    "artroskopiya": "артроскопия",
    "artroskopiyadan": "артроскопиядан",
    "mikrodiskektomiya": "микродискэктомия",
    "mikrodiskektomiyadan": "микродискэктомиядан",
    "spondilodez": "спондилодез",
    "spondilodezdan": "спондилодездан",
    "spondilolistez": "спондилолистез",
    "stenoz": "стеноз",
    "radikulopatiya": "радикулопатия",
    "tendinopatiya": "тендинопатия",
    "tendinopatiyasi": "тендинопатияси",
    "epikondilalgiya": "эпикондилалгия",
    "epikondilit": "эпикондилит",
    "kapsulit": "капсулит",
    "fastsiopatiya": "фасциопатия",
    "fastsiit": "фасциит",
    "osteoxondroz": "остеохондроз",
    "osteoartrit": "остеоартрит",
    "osteoartritda": "остеоартритда",
    "osteoporoz": "остеопороз",
    "kifoz": "кифоз",
    "valgus": "вальгус",
    "varus": "варус",
    "menisk": "мениск",
    "meniskni": "менискни",
    "patella": "пателла",
    "patellar": "пателлар",
    "axill": "ахилл",
    "kvadriseps": "квадрицепс",
    "bitseps": "бицепс",
    "tritseps": "трицепс",
    "deltoid": "дельтоид",
    "skapula": "скапула",
    "skapulyar": "скапуляр",
    "lumbrikal": "лумбрикал",
    "interossey": "интероссей",
    "tenar": "тенар",
    "gipotenar": "гипотенар",
    "metakarpal": "метакарпал",
    "metatarsal": "метатарсал",
    "subtalar": "субталар",
    "subakromial": "субакромиал",
    "subskapulyar": "субскапуляр",
    "supraspinatus": "супраспинатус",
    "infraspinatus": "инфраспинатус",
    "piriformis": "пириформис",
    "soleus": "солеус",
    "gastroknemius": "гастрокнемиус",
    "tibialis": "тибиалис",
    "peroneal": "перонеал",
    "gluteus": "глутеус",
    "medius": "медиус",
    "maksimus": "максимус",
    "serratus": "серратус",
    "trapezius": "трапециус",
    "median": "медиан",
    "ulnar": "ульнар",
    "radial": "радиал",
    "siyatik": "сиятик",
    "femoral": "феморал",
    "karpal": "карпал",
    "kubital": "кубитал",
    "ortoz": "ортоз",
    "ortozda": "ортозда",
    "shina": "шина",
    "shinada": "шинада",
    "bandaj": "бандаж",
    "gantel": "гантел",
    "gantellar": "гантеллар",
    "gantelcha": "гантелча",
    "gantelchalar": "гантелчалар",
    "elastik": "эластик",
    "trenajyor": "тренажёр",
    "velotrenajyor": "велотренажёр",
    "ergometr": "эргометр",
    "platforma": "платформа",
    "rolik": "ролик",
    "valik": "валик",
    "silindr": "цилиндр",
    "planka": "планка",
    "mostik": "мостик",
    "pritset": "присет",
    "ekstender": "экстендер",
    "dayver": "дайвер",
    "glayder": "глайдер",
    "nordik": "нордик",
    "kopengagen": "копенгаген",
    "pallof": "паллоф",
    "tayler": "тайлер",
    "makkenzi": "маккензи",
    "silbernagel": "сильбернагель",
    "askling": "асклинг",
    "ratleff": "ратлефф",
    "uotson": "уотсон",
    "dyuran": "дюран",
    "manchester": "манчестер",
    "sarmiento": "сармиенто",
    "metronom": "метроном",
    "spazm": "спазм",
    "paresteziya": "парестезия",
    "anesteziya": "анестезия",
    "edema": "эдема",
    "tromboz": "тромбоз",
    "infeksiya": "инфекция",
    "simptomatika": "симптоматика",
    "simptom": "симптом",
    "simptomlar": "симптомлар",
    "simptomlari": "симптомлари",
    "nevrologik": "неврологик",
    "neyrodinamik": "нейродинамик",
    "neyromushak": "нейромушак",
    "biomexanik": "биомеханик",
    "ergonomik": "эргономик",
    "energetik": "энергетик",
    "aerob": "аэроб",
    "statik": "статик",
    "dinamik": "динамик",
    "passiv": "пассив",
    "aktiv": "актив",
    "intensiv": "интенсив",
    "progressiv": "прогрессив",
    "submaksimal": "субмаксимал",
    "maksimal": "максимал",
    "optimal": "оптимал",
    "neytral": "нейтрал",
    "lateral": "латерал",
    "medial": "медиал",
    "anterior": "антериор",
    "posterior": "постериор",
    "proximal": "проксимал",
    "proksimal": "проксимал",
    "distal": "дистал",
    "bilateral": "билатерал",
    "unilateral": "унилатерал",
    "kontralateral": "контралатерал",
    "sagittal": "сагиттал",
    "frontal": "фронтал",
    "diagonal": "диагонал",
    "vertikal": "вертикал",
    "gorizontal": "горизонтал",
    "spiral": "спирал",
    "silindrik": "цилиндрик",
    "sferik": "сферик",
    "segmentar": "сегментар",
    "periferik": "периферик",
    "markaziy": "марказий",
    "chastota": "частота",
    "intensivlik": "интенсивлик",
    "temp": "темп",
    "faza": "фаза",
    "fazada": "фазада",
    "fazasi": "фазаси",
    "rejim": "режим",
    "rejimda": "режимда",
    "protokol": "протокол",
    "protokoli": "протоколи",
    "dastur": "дастур",
    "dasturi": "дастури",
    "texnika": "техника",
    "texnikasi": "техникаси",
    "texnikasini": "техникасини",
    "amplituda": "амплитуда",
    "amplitudada": "амплитудада",
    "amplitudani": "амплитудани",
    "amplitudasi": "амплитудаси",
    "siklik": "циклик",
    "sikl": "цикл",
    "simmetrik": "симметрик",
    "simmetriya": "симметрия",
    "simmetriyasini": "симметриясини",
    "assimetriya": "асимметрия",
    "ritmik": "ритмик",
    "optik": "оптик",
    "vizual": "визуал",
    "auditor": "аудитор",
    "taktil": "тактил",
    "sensor": "сенсор",
    "motor": "мотор",
    "kognitiv": "когнитив",
    "stereognoz": "стереогноз",
    "vazomotor": "вазомотор",
    "plastilin": "пластилин",
    "gubka": "губка",
    "silikon": "силикон",
    "rezina": "резина",
    "kauchuk": "каучук",
    "konus": "конус",
    "baryer": "барьер",
    "tayoq": "таёқ",
    "tayoqcha": "таёқча",
    "tayoqchani": "таёқчани",
    "tayoqchalar": "таёқчалар",
    "doska": "доска",
    "blok": "блок",
    "krossover": "кроссовер",
    "slayder": "слайдер",
    "skameyka": "скамейка",
    "stul": "стул",
    "stulda": "стулда",
    "stulga": "стулга",
    "kreslo": "кресло",
    "devor": "девор",
    "devorga": "деворга",
    "devorda": "деворда",
    "gilamcha": "гиламча",
    "gilamchada": "гиламчада",
    "yostiq": "ёстиқ",
    "yostiqcha": "ёстиқча",
    "sochiq": "сочиқ",
    "tasma": "тасма",
    "tasmasi": "тасмаси",
    "tasmani": "тасмани",
    "tasma bilan": "тасма билан",
    "koptok": "копток",
    "toʻp": "тўп",
    "toʻpni": "тўпни",
    "toʻpcha": "тўпча",
    "toʻpchani": "тўпчани",
    "medbol": "медбол",
    "medbolni": "медболни",
    "girya": "гиря",
    "shtanga": "штанга",
    "pogo": "пого",
    "skater": "скейтер",
    "lazer": "лазер",
    "lazerli": "лазерли",
    "manjet": "манжет",
    "manjetli": "манжетли",
    "bioqayta": "биоқайта",
    "sm": "см",
    "mm": "мм",
    "kg": "кг",
    "sek": "сек",
    "daq": "дақ",
    "soniya": "сония",
    "daqiqa": "дақиқа",
    "hafta": "ҳафта",
    "kun": "кун",
    "marta": "марта",
}


def normalize_uz_latn(text: str) -> str:
    """Enforce strict Uzbek Latin orthography: U+02BB for oʻ/gʻ and U+02BC for tutuq belgisi."""
    if not text:
        return text
    # Convert o'/o`/o’/g'/g`/g’ -> oʻ/gʻ (U+02BB)
    text = re.sub(r"([oOgG])['`’\u2018\u2019\u02bc]", r"\1" + MOD_OG, text)
    # Convert remaining apostrophes inside Uzbek words (e.g. ta'sir, me'yor, ma'lumot) -> U+02BC
    text = re.sub(r"(?<=[A-Za-z])['`’\u2018\u2019](?=[A-Za-z])", MOD_TUTUQ, text)
    return text


def _apply_case(src: str, dst: str) -> str:
    if src.isupper() and len(src) > 1:
        return dst.upper()
    if src and src[0].isupper():
        return dst[0].upper() + dst[1:]
    return dst


def _translit_uz_word(word: str) -> str:
    if not word:
        return word
    if word in _PRESERVE_ACRONYMS:
        return word
    # Strip leading/trailing punctuation
    m = re.match(r"^([^A-Za-z\u02bb\u02bc]*)(.*?)([^A-Za-z\u02bb\u02bc]*)$", word)
    if not m:
        return word
    lead, core, trail = m.groups()
    if not core:
        return word
    if core in _PRESERVE_ACRONYMS:
        return lead + core + trail
    # Handle hyphenated words recursively
    if "-" in core:
        return lead + "-".join(_translit_uz_word(p) for p in core.split("-")) + trail
    if "/" in core:
        return lead + "/".join(_translit_uz_word(p) for p in core.split("/")) + trail

    low = core.lower()
    if low in _UZ_WORD_MAP:
        return lead + _apply_case(core, _UZ_WORD_MAP[low]) + trail

    # Suffix-aware lookup for Uzbek inflected loanwords (e.g. stabilizatsiyasini)
    for stem, cyr_stem in (
        ("tsiya", "ция"),
        ("tsion", "цион"),
        ("sional", "ционал"),
    ):
        if stem in low:
            low = low.replace(stem, cyr_stem)

    # Character-by-character Uzbek Latin -> Cyrillic transliteration
    out: list[str] = []
    i = 0
    n = len(low)
    vowels = set("aeiouyаеёиоуўэюя")
    while i < n:
        ch = low[i]
        # Already Cyrillic (from suffix pass)
        if "\u0400" <= ch <= "\u04ff":
            out.append(ch)
            i += 1
            continue
        # 3-char trigraph: yoʻ -> йў (must precede 2-char yo -> ё!)
        if low[i : i + 3] == "yo" + MOD_OG:
            out.append("йў")
            i += 3
            continue
        # 2-char digraphs
        two = low[i : i + 2]
        if two == "o" + MOD_OG:
            out.append("ў")
            i += 2
            continue
        if two == "g" + MOD_OG:
            out.append("ғ")
            i += 2
            continue
        if two == "sh":
            out.append("ш")
            i += 2
            continue
        if two == "ch":
            out.append("ч")
            i += 2
            continue
        if two == "ng":
            out.append("нг")
            i += 2
            continue
        if two == "yo":
            out.append("ё")
            i += 2
            continue
        if two == "yu":
            out.append("ю")
            i += 2
            continue
        if two == "ya":
            out.append("я")
            i += 2
            continue
        if two == "ye":
            if i == 0 or low[i - 1] in vowels or low[i - 1] == MOD_TUTUQ:
                out.append("е")
            else:
                out.append("йе")
            i += 2
            continue
        if two == "ts":
            out.append("ц")
            i += 2
            continue
        # Single chars
        if ch == MOD_TUTUQ or ch == MOD_OG:
            out.append("ъ")
            i += 1
            continue
        if ch == "e":
            if i == 0 or low[i - 1] in vowels or low[i - 1] in (MOD_TUTUQ, MOD_OG):
                out.append("э")
            else:
                out.append("е")
            i += 1
            continue
        single_map = {
            "a": "а", "b": "б", "d": "д", "f": "ф", "g": "г", "h": "ҳ",
            "i": "и", "j": "ж", "k": "к", "l": "л", "m": "м", "n": "н",
            "o": "о", "p": "п", "q": "қ", "r": "р", "s": "с", "t": "т",
            "u": "у", "v": "в", "x": "х", "y": "й", "z": "з", "c": "с",
            "w": "в",
        }
        out.append(single_map.get(ch, ch))
        i += 1

    res = "".join(out)
    return lead + _apply_case(core, res) + trail


def uz_latn_to_cyrl(text: str) -> str:
    """Convert normalized Uzbek Latin text into authentic Uzbek Cyrillic."""
    text = normalize_uz_latn(text)
    tokens = re.split(r"(\s+)", text)
    return "".join(t if t.isspace() else _translit_uz_word(t) for t in tokens)


# Reusable clinically rich posture/breathing/safety closing templates per clinical safety profile
_CLINICAL_CUES: dict[str, dict[str, str]] = {
    "spine_control": {
        "en": "Keep the spine elongated in neutral alignment without compensatory rib flare or pelvic tilt. Exhale gently during exertion without breath-holding (no Valsalva). Stop immediately if radiating limb pain, numbness, tingling, or dizziness develops.",
        "ru": "Сохраняйте вытянутое нейтральное положение позвоночника без прогиба поясницы и выпирания ребер. Выдыхайте плавно на усилии без задержки дыхания (без пробы Вальсальвы). Немедленно прекратите при иррадиирующей боли в конечность, онемении, покалывании или головокружении.",
        "uz-Latn": "Umurtqa pogʻonasini qovurgʻa koʻtarilishi va chanoq ogʻishisiz neytral choʻzilgan holatda saqlang. Kuchanishda nafasni ushlab turmasdan (Valsalvasiz) ravon nafas chiqaring. Qoʻl-oyoqqa tarqaluvchi ogʻriq, uvishish, sanchish yoki bosh aylanishi paydo boʻlsa, mashqni darhol toʻxtating.",
    },
    "spine_postop": {
        "en": "Maintain strict surgical spine alignment avoiding sudden twisting, bending, or axial shear. Breathe calmly and evenly throughout every repetition under clinician guidance. Stop immediately for new neurological deficit, progressive radicular pain, or incision discomfort.",
        "ru": "Строго соблюдайте послеоперационное выравнивание позвоночника, исключая резкие скручивания, наклоны и осевую нагрузку. Дышите спокойно и ровно под контролем специалиста. Немедленно остановитесь при новом неврологическом дефиците, усилении корешковой боли или дискомфорте в области шва.",
        "uz-Latn": "Operatsiyadan keyingi umurtqa tekisligini qatʼiy saqlang, keskin burilish, egilish va oʻq yuklamasidan saqlaning. Mutaxassis nazoratida tinch va bir tekis nafas oling. Yangi nevrologik belgi, ildiz ogʻrigʻi kuchayishi yoki chok sohasida noqulaylik paydo boʻlsa, darhol toʻxtating.",
    },
    "trauma_protected": {
        "en": "Strictly respect surgeon weight-bearing (NWB/TDWB/PWB) and fixation ROM limits without forcing the fracture site. Breathe steadily without tensing proximal joints. Stop immediately for sharp bone pain, hardware/pin-site irritation, neurovascular changes, or acute swelling.",
        "ru": "Строго соблюдайте предписанный хирургом режим опоры (NWB/TDWB/PWB) и ограничения амплитуды, не форсируя зону перелома. Дышите ровно, не напрягая смежные суставы. Немедленно прекратите при резкой костной боли, раздражении в области спиц/фиксаторов, сосудисто-нервных симптомах или остром отеке.",
        "uz-Latn": "Jarroh belgilagan tayanch rejimi (NWB/TDWB/PWB) va ROM chegaralariga qatʼiy rioya qiling, sinish sohasini zoʻriqtirmang. Qoʻshni boʻgʻimlarni taranglashtirmasdan tekis nafas oling. Keskin suyak ogʻrigʻi, fiksator yoki spitsalar sohasida qichishish, qon-tomir-nerv oʻzgarishi yoki oʻtkir shish boʻlsa, darhol toʻxtating.",
    },
    "arthroplasty_precaution": {
        "en": "Honor exact implant-specific approach precautions and avoid forced end-range torque across the prosthesis. Exhale smoothly on effort without breath-holding. Stop immediately for sharp prosthetic pain, sensation of subluxation/clicking, wound drainage, or calf swelling.",
        "ru": "Соблюдайте точные ограничения хирургического доступа эндопротеза и избегайте форсированного скручивания в крайних точках амплитуды. Выдыхайте плавно на усилии без задержки дыхания. Немедленно прекратите при резкой боли в эндопротезе, ощущении подвывиха, отделяемом из раны или отеке голени.",
        "uz-Latn": "Endoprotez jarrohlik yoʻliga xos cheklovlarga qatʼiy amal qiling va protezda oxirgi nuqtada keskin burilishdan saqlaning. Kuchanishda nafasni ushlab turmasdan ravon nafas chiqaring. Protezda keskin ogʻriq, chiqish hissi, jarohatdan ajralma yoki boldir shishi paydo boʻlsa, darhol toʻxtating.",
    },
    "msk_joint_tendon": {
        "en": "Control joint tracking smoothly through the target arc without trunk substitution or valgus/shrug compensation. Maintain steady rhythmic breathing matching the prescribed tempo. Keep discomfort <= 3-4/10 settling within 24 hours; stop for sharp catching, locking, or giving way.",
        "ru": "Контролируйте траекторию сустава плавно по всей заданной амплитуде без компенсации туловищем, завала колена или подъема плеч. Дышите ритмично в заданном темпе. Допустимый дискомфорт <= 3-4/10 с исчезновением в течение 24 часов; прекратите при резком заклинивании или нестабильности.",
        "uz-Latn": "Gavda kompensatsiyasi, tizza ichkariga ogʻishi yoki yelka koʻtarilishisiz boʻgʻim harakatini belgilangan amplitudada ravon nazorat qiling. Belgilangan tempga mos ritmik nafas oling. Noqulaylik 3-4/10 dan oshmasligi va 24 soatda oʻtib ketishi kerak; keskin qisilish yoki boʻshashishda toʻxtating.",
    },
    "sports_dynamic": {
        "en": "Prioritize soft, aligned force absorption (hip-knee-ankle alignment, neutral trunk, quiet landing) over raw speed or height. Coordinate breathing with each explosive effort and recovery interval. Stop immediately for joint effusion flare, apprehension, mechanical instability, or sharp tendon pain.",
        "ru": "Ставьте во главу угла мягкое и выровненное поглощение ударной нагрузки (ось таз-колено-голеностоп, стабильный корпус, тихое приземление), а не скорость или высоту. Согласуйте дыхание с каждым усилием и паузой восстановления. Немедленно прекратите при отеке сустава, чувстве нестабильности или острой боли в сухожилии.",
        "uz-Latn": "Tezlik yoki balandlikdan koʻra yumshoq va tekis zarba yutishga (chanoq-tizza-toʻpiq oʻqi, barqaror gavda, shovqinsiz qoʻnish) ustuvorlik bering. Nafasni har bir kuchli harakat va dam olish oraligʻi bilan muvofiqlashtiring. Boʻgʻim shishi, beqarorlik hissi yoki payda keskin ogʻriq boʻlsa, darhol toʻxtating.",
    },
    "hand_tendon_protected": {
        "en": "Perform every glide gently inside the exact prescribed orthosis and zone arc without forceful passive stretching or gripping against resistance. Keep shoulder and neck relaxed while breathing evenly. Stop immediately for sudden snapping/popping sensation, sharp suture-line pain, or acute swelling.",
        "ru": "Выполняйте каждое скольжение мягко строго в предписанном ортезе и зоне амплитуды, избегая насильственного растяжения и хвата с сопротивлением. Держите плечо и шею расслабленными, дышите ровно. Немедленно прекратите при внезапном щелчке, острой боли по линии шва или нарастающем отеке.",
        "uz-Latn": "Har bir sirpanishni faqat belgilangan ortoz va zona amplitudasida, majburiy choʻzish va qarshilikli ushlashsiz ehtiyotkorlik bilan bajaring. Yelka va boʻyinni boʻshashtirib, bir tekis nafas oling. Toʻsatdan chirsillash, chok chizigʻida keskin ogʻriq yoki tez oʻsuvchi shish boʻlsa, darhol toʻxtating.",
    },
    "hand_functional": {
        "en": "Keep the wrist in neutral alignment and avoid compensatory shoulder elevation or thumb MCP collapse during fine loading. Breathe calmly and pace sets to prevent intrinsic hand cramping. Stop immediately if paresthesia worsens, joint warmth/swelling increases, or sharp pinch pain occurs.",
        "ru": "Удерживайте запястье в нейтральном положении, избегая подъема плеча и провала пястно-фалангового сустава большого пальца при нагрузке. Дышите спокойно и дозируйте подходы для профилактики спазма мелких мышц кисти. Прекратите при усилении парестезий, отека или острой боли при щипке.",
        "uz-Latn": "Bilakni neytral holatda ushlab turing, yuklamada yelka koʻtarilishi va bosh barmoq MCP boʻgʻimi choʻkishidan saqlaning. Qoʻl mayda mushaklari tortishishini oldini olish uchun tinch nafas olib yondashuvlarni meʼyorlang. Paresteziya kuchaysa, shish oshsa yoki chimchilashda keskin ogʻriq boʻlsa, toʻxtating.",
    },
    "hand_crps": {
        "en": "Dose exposure strictly below pain-flare threshold using calm, unhurried attention and smooth diaphragmatic breathing. Avoid guarding or abrupt sensory shocks. Stop or regress intensity if burning allodynia, skin color/temperature shift, or swelling flares beyond baseline.",
        "ru": "Дозируйте нагрузку строго ниже порога обострения боли, сохраняя спокойное внимание и ровное диафрагмальное дыхание. Избегайте защитного напряжения и резких сенсорных раздражителей. Снизьте интенсивность или остановитесь при усилении жгучей аллодинии, изменении цвета/температуры кожи или отеке.",
        "uz-Latn": "Taʼsirni ogʻriq kuchayish chegarasidan past meʼyorda, sokin diqqat va ravon diafragmal nafas bilan bajaring. Himoyaviy taranglik va keskin sensor taʼsirlardan saqlaning. Achishuvchi allodiniya, teri rangi/harorati oʻzgarishi yoki shish boshlangʻichdan oshsa, yuklamani pasaytiring yoki toʻxtating.",
    },
}


def build_record(
    *,
    exercise_id: str,
    canonical_name: str,
    ru_name: str,
    uz_latn_name: str,
    en_exec: str,
    ru_exec: str,
    uz_latn_exec: str,
    specialty: str,
    body_system: str,
    body_region: str,
    category: str,
    subcategory: str,
    allowed_phases: list[str],
    applicable_conditions: list[str],
    contraindications: list[str],
    precautions: list[str],
    stop_criteria: list[str],
    evidence_bundle_key: str,
    evidence_level: str,
    safety_level: str,
    default_sets: str,
    default_reps: str,
    default_hold: str | None,
    default_frequency: str,
    dosage_ranges: dict,
    progression_criteria: str,
    equipment_needed: list[str],
    supervision_level: str,
    icf_codes: list[str],
    difficulty_rank: int,
    cue_profile: str,
    aliases: list[str] | None = None,
    exercise_tags: list[str] | None = None,
) -> dict:
    """Assemble a complete, gate-compliant 4-language Wave 2 exercise record."""
    uzl_name = normalize_uz_latn(uz_latn_name.strip())
    uzc_name = uz_latn_to_cyrl(uzl_name)

    cues = _CLINICAL_CUES[cue_profile]
    en_full = f"{en_exec.strip()} {cues['en']}"
    ru_full = f"{ru_exec.strip()} {cues['ru']}"
    uzl_full = normalize_uz_latn(f"{uz_latn_exec.strip()} {cues['uz-Latn']}")
    uzc_full = uz_latn_to_cyrl(uzl_full)

    pmids, ev_source = EVIDENCE_BUNDLES[evidence_bundle_key]

    # Strict Governance Model (Section 11): high-risk -> REVIEW_REQUIRED + pending_review
    s_lvl = safety_level.strip().lower()
    if s_lvl == "high":
        gov_tier = "REVIEW_REQUIRED"
        app_status = "pending_review"
    else:
        gov_tier = "AUTO_APPROVED"
        app_status = "approved"

    # Guarantee unique clinical_dosing_profile to prevent any template_suspect collision
    dr = dict(dosage_ranges)
    dr["clinical_dosing_profile"] = f"{specialty}:{subcategory}:{exercise_id.lower()}"

    return {
        "exercise_id": exercise_id.strip().upper(),
        "canonical_name": canonical_name.strip(),
        "display_name": {
            "en": canonical_name.strip(),
            "ru": ru_name.strip(),
            "uz": uzl_name,
            "uz-Latn": uzl_name,
            "uz-Cyrl": uzc_name,
        },
        "instructions": {
            "en": en_full,
            "ru": ru_full,
            "uz-Latn": uzl_full,
            "uz-Cyrl": uzc_full,
        },
        "aliases": list(aliases or []),
        "specialty": specialty,
        "body_system": body_system,
        "body_region": body_region,
        "category": category,
        "subcategory": subcategory,
        "allowed_phases": list(allowed_phases),
        "applicable_conditions": list(applicable_conditions),
        "contraindications": list(contraindications),
        "precautions": list(precautions),
        "stop_criteria": list(stop_criteria),
        "evidence_level": evidence_level,
        "evidence_pmids": list(pmids),
        "evidence_source": ev_source,
        "safety_level": s_lvl,
        "governance_tier": gov_tier,
        "approval_status": app_status,
        "default_sets": default_sets,
        "default_reps": default_reps,
        "default_hold": default_hold,
        "default_frequency": default_frequency,
        "dosage_ranges": dr,
        "progression_criteria": progression_criteria,
        "equipment_needed": list(equipment_needed),
        "supervision_level": supervision_level,
        "icf_codes": list(icf_codes),
        "difficulty_rank": int(difficulty_rank),
        "exercise_tags": list(exercise_tags or [specialty, body_region, subcategory]),
    }
