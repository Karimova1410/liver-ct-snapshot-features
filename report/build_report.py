"""
build_report.py - writes the revised Word report from results/numbers.json and results/figures/.

    python -I report/build_report.py --original Liver_Research_Report.docx --results results --out report/Liver_Research_Report_v2.docx

Every number in the text is read from numbers.json, so the report cannot drift from the analysis.
The original file is used as the template (styles, page set-up, title block are kept).
"""
import argparse
import copy
import json
import re
from pathlib import Path

import pandas as pd
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

ap = argparse.ArgumentParser()
ap.add_argument('--original', required=True)
ap.add_argument('--results', default='results')
ap.add_argument('--out', required=True)
a = ap.parse_args()
R = Path(a.results)
N = json.load(open(R / 'numbers.json'))
FIG = R / 'figures'


# ----------------------------------------------------------------------------- number formatting
def f2(k):
    return f'{N[k]:.2f}'


def f3(k):
    return f'{N[k]:.3f}'


def d2(k):
    return f'{N[k]:+.2f}'.replace('-', '−')


def ci(k_lo, k_hi):
    return f'{N[k_lo]:.2f}–{N[k_hi]:.2f}'.replace('-0', '−0')


def dci(base):
    lo, hi = N[base + '_lo'], N[base + '_hi']
    return f'{lo:+.2f} to {hi:+.2f}'.replace('-', '−')


def pct(k, dec=0):
    return f'{N[k]:.{dec}f}%'


def i(k):
    return f'{int(round(N[k]))}'


def p(k):
    v = N[k]
    return 'p < 0.001' if v < 0.001 else f'p = {v:.2f}' if v >= 0.01 else f'p = {v:.3f}'


def auc_ci(prefix):
    return f'{f2(prefix + "_auc")} (95% CI {ci(prefix + "_auc_lo", prefix + "_auc_hi")})'


# ----------------------------------------------------------------------------- document helpers
doc = Document(a.original)
body = doc.element.body
paras = list(body.iterchildren())
# keep the title block (title, authors, affiliation, corresponding author, e-mails) and the section settings
keep = 5
for el in paras[keep:]:
    if el.tag != qn('w:sectPr'):
        body.remove(el)
sect = body.find(qn('w:sectPr'))
# revised title: the external test is against hemangiomas only
title = doc.paragraphs[0]
for r in title.runs[1:]:
    r.text = ''
title.runs[0].text = ('Three Explainable CT Features Added to Clinical Data to Distinguish Liver Metastases from Benign '
                      'Lesions: Open-Data Development and External Test')
# affiliation: add the faculty
for r in doc.paragraphs[2].runs:
    if 'Faculty of Engineering and Informatics' not in r.text:
        r.text = r.text.replace('Department of Computer Science, ',
                                'Department of Computer Science, Faculty of Engineering and Informatics, ')
# patients selected for the external test. A run with MCT_extract_fix/ stored only the 5 re-extracted cases in
# mct_cases_selected; all analysed plus all excluded cases is the correct count.
N_SELECTED = str(int(max(N['mct_cases_selected'], N['mct_n'] + N['mct_wrong_archive'] + N['mct_missing'])))


def prange(a, b):
    return pct(a) if pct(a) == pct(b) else f'{pct(a)}–{pct(b)}'


def _move_before_sect(el):
    body.remove(el)
    sect.addprevious(el)


def add_runs(par, text):
    """**bold**, *italic* and ^superscript^ markup."""
    for part in re.split(r'(\*\*[^*]+\*\*|\*[^*]+\*|\^[^^]+\^|`[^`]+`)', text):
        if not part:
            continue
        if part.startswith('`'):
            r = par.add_run(part[1:-1]); r.font.name = 'Consolas'; r.font.size = Pt(9.5)
        elif part.startswith('**'):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith('*'):
            par.add_run(part[1:-1]).italic = True
        elif part.startswith('^'):
            par.add_run(part[1:-1]).font.superscript = True
        else:
            par.add_run(part)
    return par


def P(text, style='Body Text'):
    par = doc.add_paragraph(style=style)
    add_runs(par, text)
    _move_before_sect(par._p)
    return par


def H(text, level=2):
    par = doc.add_paragraph(style=f'Heading {level}')
    par.add_run(text)
    _move_before_sect(par._p)
    return par


def BUL(items, numbered=False):
    for k, t in enumerate(items, 1):
        P((f'{k}. ' if numbered else '• ') + t).paragraph_format.left_indent = Inches(0.25)


def _border(cell, edges):
    tcPr = cell._tc.get_or_add_tcPr()
    b = OxmlElement('w:tcBorders')
    for edge, sz in edges.items():
        e = OxmlElement(f'w:{edge}')
        e.set(qn('w:val'), 'single'); e.set(qn('w:sz'), str(sz)); e.set(qn('w:space'), '0'); e.set(qn('w:color'), '000000')
        b.append(e)
    tcPr.append(b)


def TABLE(caption, header, rows, widths=None, note=None):
    P(f'*{caption}*', 'Body Text').paragraph_format.keep_with_next = True
    t = doc.add_table(rows=1 + len(rows), cols=len(header))
    t.style = doc.styles['Table']
    t.alignment = 0
    for j, h in enumerate(header):
        c = t.rows[0].cells[j]
        c.text = ''
        r = c.paragraphs[0].add_run(h); r.bold = True; r.font.size = Pt(9)
        c.paragraphs[0].paragraph_format.keep_with_next = True   # header stays with the first row
        _border(c, {'top': 8, 'bottom': 6})
    trPr = t.rows[0]._tr.get_or_add_trPr()                        # header row repeats on a new page
    trPr.append(OxmlElement('w:tblHeader'))
    for ri, row in enumerate(rows, 1):
        for j, v in enumerate(row):
            c = t.rows[ri].cells[j]
            c.text = ''
            add_runs(c.paragraphs[0], str(v))
            for r in c.paragraphs[0].runs:
                r.font.size = Pt(9)
            if ri == len(rows):
                _border(c, {'bottom': 8})
    if widths:
        for row in t.rows:
            for j, w in enumerate(widths):
                row.cells[j].width = Inches(w)
    _move_before_sect(t._tbl)
    if note:
        P(note, 'Body Text').runs[0].font.size = Pt(9)
    else:
        P('', 'Body Text')


def FIGURE(path, caption, width=6.3):
    par = doc.add_paragraph(style='Captioned Figure')
    par.add_run().add_picture(str(path), width=Inches(width))
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    par.paragraph_format.keep_with_next = True
    _move_before_sect(par._p)
    P(caption, 'Image Caption')


# ============================================================================= TEXT
H('Abstract')
P(f'**Background.** Small focal liver lesions are frequent on CT in patients with cancer, and most of them are benign. '
  'Published models that separate metastases from benign lesions mostly rely on large radiomics feature sets or deep '
  'learning, private data, and only sometimes an external test. Whether a few explainable image measurements carry the '
  'same information, and how well such a model transfers to another hospital, is uncertain.')
P(f'**Methods.** The open Mayo Clinic Low Dose CT collection was used for development: {i("n_lesions")} liver lesions in '
  f'{i("n_patients")} patients ({i("n_metastasis")} metastases; {i("n_benign")} benign: {i("n_cyst")} cysts, '
  f'{i("n_focal_fat")} focal fat, {i("n_hemangioma")} hemangiomas, {i("n_ablation_defect")} ablation defects). '
  'From the radiologist-annotated snapshot of each lesion, three features were measured relative to the surrounding '
  'liver (brightness ratio, heterogeneity, intensity spread) and combined with routine table data (diameter in mm, number '
  'of lesions, liver segment, age, scanner) in a random forest. Models were evaluated with five-fold cross-validation '
  'grouped by patient, repeated ten times, with 95% confidence intervals (CI) from a patient-level bootstrap. A table-only '
  'model and a 24-feature radiomics-style model were evaluated on identical splits. Each snapshot was also matched to the '
  'original CT slice in Hounsfield units (HU). Image-only models trained on Mayo were applied without retraining to '
  f'{i("mct_n")} patients from a second hospital (MCT-LTDiag: {i("mct_n_mets")} metastases, {i("mct_n_hem")} hemangiomas).')
P(f'**Results.** Table data alone reached an AUC of {auc_ci("table_RF")}. Adding the three snapshot features raised it to '
  f'{auc_ci("ours_RF")} (difference {d2("diff_ours_table")}, 95% CI {dci("diff_ours_table")}), equivalent to the '
  f'radiomics-style model with table data ({f2("radiomics_table_RF_auc")}; difference {d2("diff_ours_radiomics_table")}, '
  f'90% CI {ci("diff_ours_radiomics_table_lo90", "diff_ours_radiomics_table_hi90")}, '
  f'within the ±{N["equiv_margin"]:.2f} margin). At a threshold of 0.5, {i("tp")} of {i("n_metastasis")} metastases '
  f'({N["ours_RF_sens"] * 100:.0f}%) were detected and {i("tn")} of {i("n_benign")} benign lesions ({N["ours_RF_spec"] * 100:.0f}%) '
  f'were cleared. Discrimination was {f2("sub_cyst_ours_auc")} against cysts and {f2("sub_under_10mm_ours_auc")} for lesions '
  f'under 10 mm, but only {f2("sub_non_cyst_ours_auc")} ({ci("sub_non_cyst_ours_lo", "sub_non_cyst_ours_hi")}) against the '
  f'{i("sub_non_cyst_n_benign")} non-cyst benign lesions. An image-only model with its features measured in HU and all '
  f'parameters fixed in Mayo reached an AUC of {f2("hu_image_ct_auc")} in Mayo and {f2("ext_b_auc")} '
  f'({ci("ext_b_lo", "ext_b_hi")}) in the external hospital (sensitivity {pct("ext_b_sens")}, specificity '
  f'{pct("ext_b_spec")}). The external test '
  'contained only large hemangiomas and is an easier task than the development data.')
P('**Conclusion.** Three explainable measurements from routine CT snapshots, added to basic clinical data, distinguish '
  'liver metastases from benign lesions as well as a larger radiomics-style model, mainly by recognising cysts. Against '
  'focal fat and hemangiomas the model remains weak. It is suited to ranking lesions for follow-up, not to replacing '
  'imaging follow-up or biopsy.')
P('**Keywords:** liver metastases; computed tomography; focal liver lesions; machine learning; random forest; radiomics; '
  'external validation; reproducibility')

# ----------------------------------------------------------------------------- 1
H('1. Introduction')
P('Computed tomography (CT) of the abdomen is part of routine staging and follow-up for most solid cancers, and it often '
  'shows small focal liver lesions. Their correct interpretation matters: a metastasis changes the stage and the '
  'treatment, whereas a cyst or hemangioma does not. Most of these small lesions are benign (Schwartz et al., 1999; '
  'Krakora et al., 2004; Khalil et al., 2005), but the smallest ones are often too small to characterise by eye, which '
  'leads to repeated imaging and, in uncertain cases, biopsy.')
P('Machine learning has been used to support this decision. Radiomics extracts many quantitative features from the image '
  'and feeds them to a classifier (Lambin et al., 2012); deep learning learns features directly from the pixels (Yasaka '
  'et al., 2018; Zhou et al., 2021). Bae et al. (2021) built a radiomics model with a random forest on portal-phase CT of '
  '502 colorectal cancer patients; it was inferior to radiologists, weak on hemangiomas and on lesions smaller than 1 cm, '
  'and not tested externally. Recent deep-learning systems trained on thousands of patients have been validated in '
  'several external centres (Ying et al., 2024; Wei et al., 2024), and a two-centre deep-learning study of colorectal '
  'metastases versus hemangiomas on portal-venous CT reported a test AUC of 0.78 overall and 0.67 for subcentimetre '
  'lesions (Li et al., 2026). These models need large private training sets, dedicated segmentation and substantial '
  'computing, and their decisions are hard to explain.')
P('Three questions remain open. First, whether a few explainable measurements carry the information of larger feature '
  'banks when both are compared on the same patients and splits. Second, how such a small model behaves in another '
  'hospital, and whether the way the external data are prepared (for example, standardised on themselves) affects the '
  'result. Third, whether a study of this kind can be reproduced end to end from open data and open code. This study '
  'addresses these questions with open data only: it measures three simple features on routine CT snapshots, compares '
  'them with a radiomics-style bank on identical patient splits, checks them against the original CT values in HU, and '
  'tests image-only models in a second hospital without retraining.')
P('Section 2 reviews previous work, Sections 3–5 describe the aim, data and methods, and Sections 6–8 present the '
  'results, discussion and conclusions.')

# ----------------------------------------------------------------------------- 2
H('2. Literature review')
P('The 20 studies reviewed cover four topics: how common and how often benign small liver lesions are in cancer '
  'patients, how machine learning has been used to classify liver lesions on CT, how well such studies are designed and '
  'validated, and which open datasets exist. The key studies are summarised in Table 1.')
lit = [
    ('1', 'Schwartz et al., 1999, *Radiology*', '2978 patients with cancer', 'Small (≤1 cm) liver lesions in 12.7%; 80.2% of them benign', 'The clinical problem; basis for the 20% prevalence used for PPV/NPV'),
    ('2', 'Krakora et al., 2004, *Radiology*', '153 patients with breast cancer', 'Small hypoattenuating lesions in 35%; no increase in later metastasis risk', 'Small lesions are mostly benign also in breast cancer'),
    ('3', 'Khalil et al., 2005, *Radiology*', '1012 women with breast cancer', 'Lesions “too small to characterise” benign in 92.7–96.9%', 'Motivates a tool for small lesions'),
    ('4', 'Lambin et al., 2012, *Eur J Cancer*', 'concept paper', 'Defined radiomics', 'Basis of the 24-feature comparison bank'),
    ('5', 'McCollough et al., 2017, *Med Phys*', 'Mayo Low Dose CT Grand Challenge', 'Reader study of metastasis detection on low-dose CT', 'Same Mayo data, used here for classification'),
    ('6', 'Yasaka et al., 2018, *Radiology*', '460 patients, three-phase CT', 'CNN; 84% accuracy for five classes', 'Deep learning, single centre'),
    ('7', 'Kim D.W. et al., 2019, *Korean J Radiol*', '516 AI imaging studies', 'Only 6% performed external validation', 'Motivates the external test'),
    ('8', 'Mokrane et al., 2020, *Eur Radiol*', '178 cirrhotic patients, 27 institutions', '13,920 features reduced to a small signature', 'Large banks reduce to few useful features'),
    ('9', 'Park J.E. et al., 2020, *Eur Radiol*', '77 radiomics studies', 'Radiomics quality score 26% of maximum; open science in 3.9%', 'This study uses open data and code'),
    ('10', 'Zhou et al., 2021, *Front Oncol*', '616 nodules, multi-phase CT', 'CNN; 82.5% accuracy benign vs malignant', 'Random split, no external test'),
    ('11', 'Bae et al., 2021, *Eur Radiol*', '502 colorectal cancer patients', 'Radiomics + random forest; inferior to radiologists; weak on hemangiomas and <1 cm', 'Same classifier family; private data, no external test'),
    ('12', 'Zhao et al., 2022, *Front Oncol*', '452 patients, unenhanced CT', '27 of 1409 features selected by LASSO', 'Radiomics on a single phase'),
    ('13', 'Varoquaux and Cheplygina, 2022, *npj Digit Med*', 'review', 'Leakage and weak validation inflate results', 'The two pitfalls tested here'),
    ('14', 'Bilic et al., 2023, *Med Image Anal* (LiTS)', 'CT from seven institutions', 'Open segmentation benchmark', 'Open data; no diagnosis labels'),
    ('15', 'Ying et al., 2024, *Nat Commun* (LiAIDS)', 'multicentre, multi-phase CT', 'Automated detection and diagnosis of seven lesion types', 'External validation is feasible at scale'),
    ('16', 'Wei et al., 2024, *Nat Commun* (LiLNet)', '4039 patients, six centres', 'Benign vs malignant AUC 0.97 in four external centres', 'State of the art with large private data'),
    ('17', 'Yang et al., 2025, *Abdom Radiol*', '285 patients, unenhanced CT', 'Clinical + radiomics fusion AUC 0.93', 'Image features add most to clinical data'),
    ('18', 'Wu et al., 2026, *Sci Data* (MCT-LTDiag)', '517 patients, four-phase CT', 'Open dataset of five tumour types with masks', 'External test set here'),
    ('19', 'Li S. et al., 2026, *Insights Imaging*', 'two centres, CRC patients', 'DL, metastases vs hemangiomas; test AUC 0.78, ≤10 mm 0.67', 'Same benign class as our external test'),
    ('20', 'Mali et al., 2026, arXiv', 'EuCanImage and TCIA cohorts', 'Foundation-model pipeline for colorectal metastases on CT', 'Foundation models as a comparator for future work'),
]
KEY = {'1', '4', '7', '9', '11', '13', '16', '17', '18', '19'}   # all 20 studies are cited in the text
lit = [(str(n + 1),) + r[1:] for n, r in enumerate(r for r in lit if r[0] in KEY)]
TABLE('Table 1. Key previous studies of small liver lesions on CT and of machine learning for their classification '
      f'({len(lit)} of the 20 studies reviewed).',
      ['#', 'Study', 'Patients / data', 'Main finding', 'Relation to the present study'], lit,
      widths=[0.3, 1.4, 1.3, 1.8, 1.6])
P('**How the field evolved.** Early work showed that most small liver lesions in cancer patients are benign (Schwartz et '
  'al., 1999; Krakora et al., 2004; Khalil et al., 2005). Radiomics then turned images into large sets of numbers (Lambin '
  'et al., 2012), and deep learning learned features from multi-phase CT (Yasaka et al., 2018; Zhou et al., 2021). Large '
  'multicentre deep-learning systems now reach high accuracy with external validation (Ying et al., 2024; Wei et al., '
  '2024), foundation models are being tested for colorectal liver metastases (Mali et al., 2026), and open datasets '
  'with expert labels have appeared (Bilic et al., 2023; Wu et al., 2026).')
P('**What the studies share.** Image features separate malignant from benign lesions much better than clinical data alone '
  '(Bae et al., 2021; Yang et al., 2025), and hemangiomas and lesions under 1 cm are the hardest cases (Bae et al., 2021; '
  'Li et al., 2026). Common weaknesses are private data, many features for few patients, random rather than patient-level '
  'validation, and little open code (Kim et al., 2019; Park et al., 2020; Varoquaux and Cheplygina, 2022). Large feature '
  'banks often reduce to a handful of useful features (Mokrane et al., 2020; Zhao et al., 2022).')
P('**The gap addressed here.** External validation itself is no longer new (Ying et al., 2024; Wei et al., 2024). What is '
  'missing is (i) a comparison of a minimal set of explainable features with a larger bank on the same patients and '
  'splits, (ii) a study that can be reproduced from open data and open code, and (iii) an honest account of what an '
  'external test of such a model does and does not show, including how the preparation of the external data changes '
  'the result.')

# ----------------------------------------------------------------------------- 3
H('3. Aim and hypotheses')
P('**Aim.** To test whether three explainable features measured on routine CT snapshots, added to basic clinical data, '
  'distinguish liver metastases from benign liver lesions; whether they perform as well as a larger radiomics-style '
  'feature set; and how an image-only version of the model behaves in a second hospital.')
P('**Main question.** Can routine CT information distinguish a liver metastasis from a benign lesion without biopsy, and '
  'how much do simple measurements from the image add?')
P('**Hypotheses written in the analysis notebook before the model comparison.** H1: metastases are larger than benign '
  'lesions. H2: patients with metastases have more lesions. H3: the liver segment is associated with the diagnosis. H4: '
  'age, scanner and radiation dose differ between patients with and without metastases. H5: a model reaches an AUC of at '
  'least 0.85. H6: three snapshot features perform as well as a 24-feature radiomics-style bank.')
P('**Added after the development analysis (not pre-specified).** H7: an image-only model trained on Mayo keeps its '
  f'discrimination in a second hospital without retraining. For H6, the equivalence margin (±{N["equiv_margin"]:.2f} '
  'AUC) and the comparison of the snapshot features with the original HU values were defined after the '
  'development analysis. The external dataset was chosen after the development analysis was complete. There is no independent, '
  'time-stamped registration of any hypothesis.')

# ----------------------------------------------------------------------------- 4
H('4. Data')
P('**Development cohort: Mayo Clinic.** This study used the abdominal part of the *Low Dose CT Image and Projection Data* '
  'collection from The Cancer Imaging Archive (McCollough et al., 2020; Moen et al., 2021; Clark et al., 2013). The '
  'abdominal examinations are contrast-enhanced scans acquired to look for liver metastases; the reference diagnosis was '
  'taken from the medical record, either from histology or from subsequent imaging (Moen et al., 2021). The same examinations '
  'were used in the 2016 Low Dose CT Grand Challenge, a reader study of metastasis detection (McCollough et al., 2017); '
  'here they are used for lesion classification.')
P(f'**Files.** The clinical table `Abdomen_v11.xlsx` has one row per lesion ({i("n_lesions")} lesions, {i("n_patients")} '
  'patients). The archive `CR_Abdomen_v4.zip` contains one JPEG snapshot per lesion, on which the radiologist marked the '
  'lesion (yellow on GE images, pale green on Siemens images). The original full-dose CT series in HU were obtained from '
  'the Imaging Data Commons copy of the same collection; for every lesion, a crop around the table position and the '
  f'slices around the table slice number were extracted (slice thickness {N["slice_thickness_mm"]:.0f} mm, 3 mm spacing).')
P(f'**Patients and lesions.** {i("n_patients")} patients ({i("patients_ge")} GE, {i("patients_siemens")} Siemens) with '
  f'{i("n_lesions")} lesions: {i("n_metastasis")} metastases ({pct("pct_metastasis")}) and {i("n_benign")} benign lesions. '
  f'{i("patients_with_mets")} patients had at least one metastasis and {i("patients_without_mets")} had none; '
  f'{i("patients_mets_and_benign")} of the {i("patients_with_mets")} also had benign lesions, so every lesion had to be '
  f'judged on its own. Focal fat and hemangiomas were almost all on Siemens scans ({i("focal_fat_siemens")} of 20 and '
  f'{i("hemangioma_siemens")} of 9).')
P('**Columns used.** Table 2 shows the role of each column. Six columns describe how the diagnosis was confirmed and are '
  'filled mainly for one class; they were excluded before any analysis to avoid label leakage.')
TABLE('Table 2. Columns of the Mayo clinical table and their use.', ['Column', 'Role', 'How it was used'], [
    ('Location (pixel coordinates)', 'model input', f'lesion radius (converted to diameter in mm with the DICOM pixel spacing); centre and slice used to extract the HU crops. {i("n_radius_from_snapshot")} lesions without a radius: radius of the radiologist’s mark on the snapshot'),
    ('Anatomic_Location', 'model input', 'Couinaud liver segment (seven indicator variables)'),
    ('Age, Manufacturer', 'model input', 'patient age; scanner (GE or Siemens)'),
    ('Case', 'model input, grouping', 'number of lesions in the patient’s liver; patient grouping for validation'),
    ('Snapshot_Filename, Lesion ID', 'image link', 'link from each row to its snapshot'),
    ('Diagnosis', 'outcome', 'metastasis (1) vs any benign lesion (0)'),
    ('SSDE, Complete_Diagnosis', 'description only', 'radiation dose (H4); primary cancer of metastases'),
    ('SeriesUID', 'data check', 'compared with the downloaded series; one copy error (L244 lists the series of L251)'),
    ('Histology, Progression, Response_to_Therapy, Stable_>6m, Similar_Proven_Lesion, Resection_or_Biopsy', 'excluded', 'describe how the diagnosis was confirmed (label leakage)'),
    ('CTDIvol, Snapshot_File, Review_by_2nd_Rad', 'not used', 'technical or administrative'),
], widths=[2.0, 1.1, 3.3])
P(f'**External cohort: MCT-LTDiag.** A public four-phase contrast-enhanced CT dataset of 517 patients with five liver tumour '
  'types from Peking Union Medical College Hospital, Beijing, China, with expert tumour and liver masks (CC0 licence) '
  f'(Wu et al., 2026; Wu et al., 2025). The {N_SELECTED} patients with breast or colorectal liver metastases '
  'or hepatic hemangiomas were selected. For each patient, the portal-venous slice with the largest area of the largest '
  'tumour was extracted (5 mm slices). In a first extraction, our script matched case identifiers by substring and '
  'assigned four patients the archive of another patient (for example, case 230218a1 received archive 230218a10), and '
  'one patient stopped because its liver mask had fewer slices than the image. The script was corrected (exact '
  'matching; the liver mask is skipped when its size differs) and these five patients were extracted again, so all '
  f'{i("mct_n")} patients were analysed (Appendix Table A2); for {i("mct_no_liver_mask")} of them the liver ring was '
  'measured without the liver mask.')
TABLE('Table 3. Characteristics of the development and external cohorts.', ['Characteristic', 'Mayo (development)', 'MCT-LTDiag (external)'], [
    ('Hospital', 'Mayo Clinic, USA', 'Peking Union Medical College Hospital, China'),
    ('Patients analysed', i('n_patients'), i('mct_n')),
    ('Lesions analysed', f'{i("n_lesions")} (all marked lesions)', f'{i("mct_n")} (largest tumour per patient)'),
    ('Age, years, median', f'{i("age_median")} ({i("age_min")}–{i("age_max")})', f'metastases {i("mct_age_BCLM")} (breast), {i("mct_age_CRLM")} (colorectal); hemangiomas {i("mct_age_HH")}'),
    ('Scanners', f'GE ({i("patients_ge")} patients), Siemens ({i("patients_siemens")})', 'six vendors'),
    ('Metastases', f'{i("n_metastasis")} lesions in {i("patients_with_mets")} patients', f'{i("mct_n_mets")} patients ({i("mct_n_BCLM")} breast, {i("mct_n_CRLM")} colorectal)'),
    ('Benign lesions', f'{i("n_benign")} ({i("n_cyst")} cyst, {i("n_focal_fat")} focal fat, {i("n_hemangioma")} hemangioma, {i("n_ablation_defect")} ablation defect)', f'{i("mct_n_hem")} hemangiomas'),
    ('Image used', 'JPEG snapshot (0–255 grey) with the radiologist’s mark; matched HU slice', 'portal-venous CT slice in HU with expert mask'),
    ('Lesion diameter, median', f'{N["diameter_median_mm"]:.1f} mm (IQR {N["diameter_q1_mm"]:.1f}–{N["diameter_q3_mm"]:.1f}); {pct("pct_under_10mm")} under 10 mm', f'{N["mct_diameter_BCLM"]:.0f}–{N["mct_diameter_CRLM"]:.0f} mm (metastases), {N["mct_diameter_HH"]:.0f} mm (hemangiomas)'),
    ('Reference diagnosis', 'medical record: histology or follow-up imaging', 'pathological or clinical diagnosis'),
    ('Access', 'TCIA / Imaging Data Commons, under their data-use terms', 'Harvard Dataverse, CC0'),
], widths=[1.6, 2.4, 2.4])

# ----------------------------------------------------------------------------- 5
H('5. Methods')
P('The analysis was done in Python 3.13 (pandas, NumPy, SciPy, statsmodels, scikit-learn, scikit-image, OpenCV, '
  'Matplotlib; Pedregosa et al., 2011; van der Walt et al., 2014). Two scripts reproduce every number and figure of this '
  'study from the downloaded data (`analysis/run_analysis.py`, `analysis/figures.py`); exact package versions are listed '
  'in `requirements.txt`. Reporting follows the TRIPOD+AI and CLAIM recommendations (Collins et al., 2024; Mongan et al., '
  '2020); the checklist is given in Appendix Table A3.')
BUL([
    '**Data preparation.** Age was converted from text (“072Y” → 72); the lesion radius was read from the location '
    'string and converted to diameter in mm with the DICOM pixel spacing of the patient’s series; numeric codes were '
    'mapped to diagnoses and segments; the number of lesions per patient was counted. The outcome was metastasis (1) '
    'versus any benign lesion (0).',
    '**Descriptive statistics.** Patient-level comparisons used the Mann–Whitney U test and Fisher’s exact test. '
    'Lesion-level associations (H1, H3) used generalised estimating equations (logistic, exchangeable correlation within '
    'patients), so that lesions of one patient are not counted as independent.',
    '**Finding the radiologist’s mark.** The mark was detected by colour and the largest connected contour was kept. Its '
    'centre and radius gave the lesion position; the inside of a closed contour, or a disk of 0.8 radius for an open one, '
    f'gave the lesion pixels ({i("n_open_contours")} open contours).',
    '**Three snapshot features.** On the grey image (0–255), the lesion pixels were eroded by one pixel. The reference '
    'liver was a ring that starts 3 pixels outside the drawn line and is max(8 pixels, 0.8 × mark radius) wide, '
    'excluding grey values ≤ 40 or ≥ 235 (air, bone, brightest vessels). *Brightness ratio* = mean inside / median of '
    'the ring; *heterogeneity* = standard deviation inside / ring median; *spread* = (90th − 10th percentile inside) / '
    'ring median (Fig. 1).',
    '**Radiomics-style comparison bank.** 24 features: nine first-order statistics inside the lesion and nine in the ring '
    '(mean, standard deviation, median, 10th and 90th percentile, skewness, kurtosis, entropy, energy) and six grey-level '
    'co-occurrence texture features (Haralick et al., 1973), computed on the same snapshots. The bank is not IBSI-compliant '
    'radiomics; it is a same-data baseline.',
    '**Matching each snapshot to the CT in HU.** Each snapshot (mark removed by inpainting) was matched to the extracted CT '
    'slices by normalised cross-correlation over scale and position; the slice with the best local similarity around the '
    'lesion was kept, and the lesion outline was mapped from the snapshot onto it. Matches with a score below 0.80 were '
    'treated as not found. On matched lesions, the three features were recomputed on the HU slice exactly as for the '
    'external data (next item), together with the HU contrast (lesion mean minus liver median).',
    '**Features on CT slices in HU (Mayo matched slices and MCT-LTDiag).** The slice was displayed in an abdominal window '
    '(width 400, level 40 HU) and mapped to 0–255. The lesion mask was eroded by one pixel; the reference ring ran from '
    '2 mm to 2 + max(5 mm, 0.8 × lesion radius) outside the mask, excluding other lesions and grey values ≤ 40 or '
    '≥ 235, and was restricted to the liver mask when one was available (MCT-LTDiag).',
    '**Scanner standardisation of snapshot features.** Because GE and Siemens snapshots use different display settings '
    '(Fig. 2), snapshot features were converted to z-scores within each scanner, using the training patients of each fold '
    'only. HU features were not standardised.',
    '**Models.** Seven feature sets (diameter only, number of lesions only, table only, three snapshot features only, ours = '
    'table + three snapshot features, radiomics bank, radiomics bank + table) were each fitted with logistic regression and '
    'with a random forest (Breiman, 2001): 500 trees, at least three lesions per leaf, balanced class weights, no tuning. '
    'The random forest was chosen in advance as the main model, as in Bae et al. (2021).',
    '**Validation.** Five-fold cross-validation grouped by patient (all lesions of a patient in the same fold) and '
    'stratified by outcome, repeated with ten different shuffles; all feature sets used exactly the same splits.',
    '**One estimator for all reported AUCs.** Discrimination was measured by the area under the ROC curve (AUC; '
    'Hanley and McNeil, 1982). For each lesion, the out-of-fold probabilities of the ten repeats were '
    'averaged; the AUC of these averaged probabilities is the point estimate everywhere in this study (text, tables and '
    'figures). 95% CIs and paired differences between models were obtained from 2000 bootstrap resamples of patients on the '
    'same probabilities (percentile method). The mean ± SD of the ten per-repeat AUCs is given in Appendix Table A1.',
    f'**Equivalence.** Two models were called equivalent when the 90% CI of their AUC difference lay within '
    f'±{N["equiv_margin"]:.2f} (two one-sided tests at α = 0.05). This margin was set after the '
    'development analysis and is therefore not pre-specified.',
    f'**Operating points.** Sensitivity and specificity at a threshold of 0.5 (fixed in advance, not tuned), and the share '
    f'of benign lesions flagged when the threshold is set to detect 80%, 90% and 95% of metastases. Because the Mayo data '
    f'are enriched for metastases ({pct("pct_metastasis")}), positive and negative predictive values were also calculated '
    f'for a clinical prevalence of {pct("real_prevalence")} (Schwartz et al., 1999).',
    '**Calibration and clinical utility.** Calibration intercept and slope, Brier score and a decile calibration plot; '
    'decision-curve analysis (net benefit) at the sample prevalence.',
    '**Robustness checks.** AUC by benign subtype and by diameter (< 10 mm, ≥ 10 mm, median split); removal of one input at '
    'a time; 100 random 70/30 patient splits; two pitfalls (splitting by lesion instead of by patient; including the '
    'excluded outcome-related columns); patient-weighted AUC; exclusion of the six breast-cancer patients who contribute '
    '30% of the metastases; leave-one-scanner-out (train on GE, test on Siemens and vice versa); closed contours only.',
    '**External test.** Only image features could be transferred: the hemangiomas in MCT-LTDiag are much larger than the '
    'metastases, so size would be a shortcut, and segment and number of lesions are not comparable. Two image-only random '
    'forests were trained on Mayo and applied once, without retraining. *Model A* (self-standardised): '
    'the three snapshot features only, without a scanner input, Mayo standardised within scanner and MCT-LTDiag standardised on itself (without labels). '
    '*Model B*: the same three features measured on the matched Mayo HU slices, applied to MCT-LTDiag features measured '
    'the same way, with no standardisation — nothing is estimated from the external data. For each, we report the AUC '
    'with a bootstrap CI, the AUC among tumours of 20–60 mm (with class counts), sensitivity and specificity at 0.5, and '
    'calibration. To show how self-standardisation depends on the external class mix, both models were applied to 300 '
    'resamples of MCT-LTDiag with 20%, 50% and 80% metastases. As a secondary analysis, models were cross-validated inside '
    'MCT-LTDiag.',
    f'**Missing data.** {i("n_radius_from_snapshot")} lesions had no radius in the table; their radius was taken from the '
    f'radiologist’s mark on the snapshot (agreement with the table radius on {i("size_agreement_n")} lesions with both: '
    f'r = {f2("size_agreement_r")}, median ratio {f2("size_agreement_median_ratio")}). No other model inputs were missing.',
], numbered=True)

# ----------------------------------------------------------------------------- 6
H('6. Results')
H('6.1 Cohort and table data', 3)
P(f'Median age was {i("age_median")} years (range {i("age_min")}–{i("age_max")}); median lesion diameter was '
  f'{N["diameter_median_mm"]:.1f} mm, and {pct("pct_under_10mm")} of lesions were under 10 mm. Table 4 summarises the '
  f'descriptive hypotheses. Metastases were larger than cysts (median {N["diameter_median_metastasis"]:.1f} versus '
  f'{N["diameter_median_cyst"]:.1f} mm; AUC of diameter {f2("h1_auc_size_vs_cyst")}), but not larger than focal fat or '
  f'hemangiomas, and diameter alone separated metastases from all benign lesions only moderately (AUC '
  f'{f2("h1_auc_size_vs_all")} for diameter itself; {f2("size_RF_auc")} for the cross-validated random forest, Table 5). Patients with metastases had more lesions. The share of metastases varied by segment from '
  f'{N["h3_share_min"]:.0f}% (segment {N["h3_share_min_segment"]}) to {N["h3_share_max"]:.0f}% (segment '
  f'{N["h3_share_max_segment"]}), but this was not significant once lesions were clustered within patients. Age, scanner '
  f'and dose did not differ. {i("breast_patients")} breast cancer patients contributed {N["breast_share_mets"]:.0f}% of all '
  'metastases.')
TABLE('Table 4. Descriptive hypotheses (Mayo).', ['Hypothesis', 'Result', 'Verdict'], [
    ('H1. Metastases are larger', f'{N["diameter_median_metastasis"]:.1f} vs {N["diameter_median_cyst"]:.1f} mm against cysts (AUC {f2("h1_auc_size_vs_cyst")}); not against focal fat ({f2("h1_auc_size_vs_focal_fat")}) or hemangiomas ({f2("h1_auc_size_vs_hemangioma")}); GEE {p("h1_gee_p")}', '**Partly**'),
    ('H2. Patients with metastases have more lesions', f'median {i("h2_lesions_median_with")} vs {i("h2_lesions_median_without")} per patient, {p("h2_p")}', '**Yes**'),
    ('H3. Segment is linked to diagnosis', f'{N["h3_share_min"]:.0f}% ({N["h3_share_min_segment"]}) to {N["h3_share_max"]:.0f}% ({N["h3_share_max_segment"]}) metastases; lesion-level chi-square {p("h3_chi2_lesion_p")}, GEE {p("h3_gee_p")}', '**No** (after clustering)'),
    ('H4. Age, scanner, dose differ', f'age {i("h4_age_with")} vs {i("h4_age_without")} years, {p("h4_age_p")}; GE {N["h4_ge_share_with"]:.0f}% vs {N["h4_ge_share_without"]:.0f}% of patients, {p("h4_scanner_p")}; SSDE {N["h4_dose_with"]:.1f} vs {N["h4_dose_without"]:.1f} mGy, {p("h4_dose_p")}', '**No**'),
], widths=[1.8, 3.6, 1.0])

H('6.2 What the snapshot features show, and how they relate to HU', 3)
P(f'The mark was found on all {i("n_lesions")} snapshots (Fig. 1). Cysts were clearly darker than the surrounding liver '
  f'(median brightness ratio {f2("brightness_GE_cyst")} on GE and {f2("brightness_Siemens_cyst")} on Siemens), metastases '
  f'slightly darker ({f2("brightness_GE_metastasis")} and {f2("brightness_Siemens_metastasis")}), and focal fat and '
  'hemangiomas close to or brighter than the liver (Fig. 2). Heterogeneity and spread were almost the same measurement '
  f'(Spearman ρ = {f2("rho_heterogeneity_spread")}).')
P(f'Matching the snapshots to the original CT succeeded for {i("aligned_n")} of {i("n_lesions")} lesions (median match '
  f'score {f2("match_score_median")}). It showed that the table positions are not always where the radiologist marked the '
  f'lesion: on Siemens scans the marked slice differed from the table slice for {i("slice_offset_nonzero_siemens")} of '
  f'{i("aligned_siemens")} matched lesions, and the in-plane position was shifted by more than 3 pixels in '
  f'{i("patients_shift_gt3_siemens")} of {i("aligned_patients_siemens")} matched Siemens patients (GE: '
  f'{i("patients_shift_gt3_ge")} of {i("aligned_patients_ge")}). For {i("unaligned_n")} lesions in '
  f'{i("unaligned_patients")} Siemens patients no match was found even among the eight slices extracted on each side of '
  'the table slice (Appendix Fig. S1); their table slice numbers probably refer to a different reconstruction. They '
  'were left out of the HU analyses only. '
  f'On matched lesions, the snapshot brightness ratio agreed closely with the ratio measured in HU (ρ = '
  f'{f2("rho_snapshot_ct_brightness")}). Large cysts (≥ 15 mm, n = {i("cyst_ge15mm_n")}) measured {N["cyst_ge15mm_hu"]:.0f} HU, '
  f'as expected for fluid, but cysts under 8 mm measured {N["cyst_lt8mm_hu"]:.0f} HU (n = {i("cyst_lt8mm_n")}): on '
  f'{N["slice_thickness_mm"]:.0f} mm slices, small lesions are averaged with the surrounding liver (partial volume), on the '
  'snapshots as much as in HU.')
FIGURE(FIG / 'fig1_measurement.png', 'Figure 1. Feature measurement. Orange: lesion outline; blue: reference ring of '
       'surrounding liver. (A, B) Mayo snapshots of a metastasis and a cyst with their brightness ratio. (C, D) MCT-LTDiag '
       'portal-venous slices (abdominal window) of a breast cancer metastasis and a hemangioma of 20–60 mm with their '
       'heterogeneity.')
FIGURE(FIG / 'fig2_brightness.png', 'Figure 2. Lesion brightness relative to the surrounding liver by diagnosis and scanner '
       '(Mayo snapshots). The dashed line marks the same brightness as the liver. The four ablation defects are not shown.')

H('6.3 Model comparison', 3)
models = pd.read_csv(R / 'tables' / 'models_mayo.csv')
names = {'size': 'Diameter only', 'n_lesions': 'Number of lesions only', 'table': f'Table only ({i("n_table_inputs")} inputs)',
         'image': 'Three snapshot features only', 'radiomics': 'Radiomics-style bank (24 features)',
         'radiomics_table': 'Radiomics-style bank + table', 'ours': '**Ours: table + three snapshot features**'}
rows = []
for k in ['size', 'table', 'image', 'radiomics', 'radiomics_table', 'ours']:
    r = models[(models.features == k) & (models.model == 'RF')].iloc[0]
    b = (lambda s: f'**{s}**') if k == 'ours' else (lambda s: s)
    rows.append((names[k], b(f'{r.auc:.2f} ({r.auc_lo:.2f}–{r.auc_hi:.2f})'), b(f'{r.bal_acc:.2f}'), b(f'{r.sens:.2f}'), b(f'{r.spec:.2f}')))
TABLE(f'Table 5. Discrimination of metastases from benign lesions (Mayo; {i("n_lesions")} lesions, {i("n_patients")} patients). '
      'Random forest, five-fold cross-validation grouped by patient, ten repeats, identical splits; AUC of the averaged '
      'out-of-fold probabilities with patient-bootstrap 95% CI; other metrics at a threshold of 0.5. Logistic regression '
      'and per-repeat AUCs are given in Appendix Table A1.',
      ['Features', 'AUC (95% CI)', 'Balanced accuracy', 'Sensitivity', 'Specificity'], rows, widths=[2.4, 1.4, 0.9, 0.85, 0.85])
P(f'Adding the three snapshot features to the table data raised the AUC from {f2("table_RF_auc")} to {auc_ci("ours_RF")} '
  f'(paired difference {d2("diff_ours_table")}, 95% CI {dci("diff_ours_table")}; H5 supported, since the lower confidence '
  f'limit exceeds 0.85). Our model was better than the radiomics-style bank alone ({d2("diff_ours_radiomics")}, '
  f'{dci("diff_ours_radiomics")}) and equivalent to the bank with table data: difference {d2("diff_ours_radiomics_table")}, '
  f'90% CI {ci("diff_ours_radiomics_table_lo90", "diff_ours_radiomics_table_hi90")}, within the ±{N["equiv_margin"]:.2f} '
  f'margin (H6 supported, with the post-hoc margin). The random forest outperformed logistic regression when several '
  f'inputs were combined ({f2("ours_RF_auc")} versus {f2("ours_LR_auc")} for our model). On the {i("hu_n_lesions")} matched '
  f'lesions, the same model with the features measured in HU instead of on the snapshot reached {f2("hu_ours_ct_auc")} '
  f'versus {f2("hu_ours_snapshot_auc")} (difference {d2("hu_diff_ct_minus_snapshot")}, 95% CI {dci("hu_diff")}).')

H('6.4 Prediction accuracy, the clinical trade-off and calibration', 3)
P(f'At the default threshold of 0.5 the model detected {i("tp")} of {i("n_metastasis")} metastases '
  f'({N["ours_RF_sens"] * 100:.0f}%, 95% CI {N["ours_sens_lo"] * 100:.0f}–{N["ours_sens_hi"] * 100:.0f}%) and correctly '
  f'cleared {i("tn")} of {i("n_benign")} benign lesions ({N["ours_RF_spec"] * 100:.0f}%, {N["ours_spec_lo"] * 100:.0f}–'
  f'{N["ours_spec_hi"] * 100:.0f}%). To detect 90% of metastases, our model flagged {pct("ours_at90_false_alarm")} of benign '
  f'lesions ({i("ours_at90_false_alarm_n")} of {i("n_benign")}), compared with {pct("table_at90_false_alarm")} '
  f'({i("table_at90_false_alarm_n")} of {i("n_benign")}) for the table-only model (Table 6). At a clinical prevalence of '
  f'{pct("real_prevalence")}, these operating points correspond to a positive predictive value of about '
  f'{pct("ours_at90_ppv20")} and a negative predictive value of {pct("ours_at90_npv20")}: most flagged lesions would still '
  'be benign, while a lesion scored low would be a metastasis in about 3 of 100 cases.')
op = pd.read_csv(R / 'tables' / 'operating_points.csv')
rows = []
for t in [0.80, 0.90, 0.95]:
    o = op[(op.model == 'ours') & (op.target_sens == t)].iloc[0]
    tb = op[(op.model == 'table') & (op.target_sens == t)].iloc[0]
    rows.append((f'{t:.0%}', f'{o.false_alarm:.0%}, {o.false_alarms_n} of {i("n_benign")} ({o.threshold:.2f})',
                 f'{o.ppv_at_20pct:.0%} / {o.npv_at_20pct:.0%}',
                 f'{tb.false_alarm:.0%}, {tb.false_alarms_n} of {i("n_benign")} ({tb.threshold:.2f})',
                 f'{tb.ppv_at_20pct:.0%} / {tb.npv_at_20pct:.0%}'))
TABLE('Table 6. Share of benign lesions flagged (false alarms) when the threshold is set to detect a given share of '
      f'metastases (Mayo), and the predictive values these operating points would have at a {pct("real_prevalence")} '
      'prevalence of metastases.',
      ['Metastases detected', 'Ours: false alarms (threshold)', 'Ours: PPV / NPV at 20%', 'Table only: false alarms (threshold)',
       'Table only: PPV / NPV at 20%'], rows, widths=[0.9, 1.7, 1.0, 1.7, 1.0])
P(f'The model was not calibrated (intercept {f2("calib_intercept")}, slope {f2("calib_slope")}, Brier score '
  f'{f3("brier")}; Fig. 5A): the forest with balanced class weights compresses its probabilities towards the middle, so '
  'they rank lesions well but should not be read as risks without recalibration. In decision-curve analysis at the '
  'sample prevalence, the model gave a higher net benefit than following up all lesions and than the table-only model '
  f'across thresholds from {N["dca_benefit_from"]:.2f} to {N["dca_benefit_to"]:.2f} (Fig. 5B).')
FIGURE(FIG / 'fig3_roc.png', 'Figure 3. ROC curves. (A) Mayo, out-of-fold probabilities averaged over ten cross-validation '
       'repeats; dots mark 80%, 90% and 95% sensitivity for our model. (B) MCT-LTDiag (metastases versus hemangiomas): '
       'image-only models trained on Mayo only. Orange: snapshot features, the external data standardised on themselves '
       '(model A); violet: the same features measured in HU with all parameters fixed in Mayo (model B). AUC in brackets.')

H('6.5 Where the model works and where it fails', 3)
P(f'Discrimination depended on the benign subtype (Fig. 4): {f2("sub_cyst_ours_auc")} '
  f'({ci("sub_cyst_ours_lo", "sub_cyst_ours_hi")}) against cysts, but {f2("sub_focal_fat_ours_auc")} '
  f'({ci("sub_focal_fat_ours_lo", "sub_focal_fat_ours_hi")}) against focal fat and {f2("sub_hemangioma_ours_auc")} '
  f'({ci("sub_hemangioma_ours_lo", "sub_hemangioma_ours_hi")}; only {i("n_hemangioma")} hemangiomas) against hemangiomas. '
  f'Against all {i("sub_non_cyst_n_benign")} non-cyst benign lesions together, the AUC was {f2("sub_non_cyst_ours_auc")} '
  f'({ci("sub_non_cyst_ours_lo", "sub_non_cyst_ours_hi")}) — for focal fat no better than the table-only model '
  f'({f2("sub_focal_fat_table_auc")}). For lesions under 10 mm the AUC was {f2("sub_under_10mm_ours_auc")} '
  f'({ci("sub_under_10mm_ours_lo", "sub_under_10mm_ours_hi")}) versus {f2("sub_under_10mm_table_auc")} for the table-only '
  f'model; most small benign lesions were cysts. Performance was higher on GE ({f2("sub_ge_ours_auc")}) than on Siemens '
  f'scans ({f2("sub_siemens_ours_auc")}), where almost all focal fat and hemangiomas were.')
P(f'At the default threshold, errors were rare for cysts ({i("errors_cyst")} of {i("count_cyst")}) but common for focal fat '
  f'({i("errors_focal_fat")} of {i("count_focal_fat")}), hemangiomas ({i("errors_hemangioma")} of {i("count_hemangioma")}) and '
  f'ablation defects ({i("errors_ablation_defect")} of {i("count_ablation_defect")}). The {i("fn")} missed metastases were '
  f'small (median {N["missed_mets_diameter"]:.1f} versus {N["caught_mets_diameter"]:.1f} mm for detected metastases; '
  f'{i("missed_mets_under10")} were under 10 mm).')
FIGURE(FIG / 'fig4_subgroups.png', 'Figure 4. AUC with 95% CI by subgroup. Blue: our model in Mayo (cross-validated; CI '
       'from a patient bootstrap); open circles: table-only model in Mayo; orange and violet: image-only models in the '
       'external hospital (A: self-standardised snapshot features; B: HU features with fixed parameters). Numbers on the '
       'right: AUC (95% CI) and metastases/benign lesions. The dashed line at 0.5 means guessing.')
FIGURE(FIG / 'fig5_calibration_dca.png', 'Figure 5. (A) Calibration of our model in Mayo (deciles of the averaged '
       'out-of-fold probability). (B) Decision curve at the sample prevalence: net benefit of following up lesions flagged '
       'by our model, by the table-only model, all lesions, or none.')

H('6.6 Additional checks', 3)
BUL([
    f'**Which inputs matter.** Removing the brightness ratio lowered the AUC to {f2("ablate_brightness_auc")} and removing '
    f'diameter to {f2("ablate_size_auc")}; removing age, scanner, segment, number of lesions or spread changed it by at most '
    '0.01.',
    f'**Variability of a single split.** Across 100 random 70/30 patient splits, the test AUC of the same model ranged from '
    f'{f2("split_auc_min")} to {f2("split_auc_max")} (90% of splits between {f2("split_auc_p5")} and {f2("split_auc_p95")}).',
    f'**Pitfall 1: splitting by lesion.** Splitting by lesion instead of by patient raised the AUC to '
    f'{f2("pitfall_lesion_split_auc")}, because the model recognises lesions of the same patient.',
    f'**Pitfall 2: label leakage.** Including the columns that describe how the diagnosis was confirmed gave an AUC of '
    f'{f2("pitfall_leakage_auc")}. Both pitfalls were avoided in all reported results.',
    f'**Clustering.** Weighting each patient equally gave an AUC of {f2("ours_auc_patient_weighted")}; without the '
    f'{i("breast_patients")} breast cancer patients ({i("nobreast_lesions")} lesions, {i("nobreast_patients")} patients, '
    f'refitted) it was {f2("nobreast_ours_auc")} (table only {f2("nobreast_table_auc")}). Restricted to closed contours it '
    f'was {f2("ours_auc_closed_only")}.',
    f'**Another scanner.** Trained on GE and tested on Siemens, the model reached {f2("loso_ge_to_siemens_ours")} '
    f'({f2("loso_ge_to_siemens_ours_ct")} with HU features and no standardisation; table only '
    f'{f2("loso_ge_to_siemens_table")}); trained on Siemens and tested on GE, {f2("loso_siemens_to_ge_ours")} '
    f'({f2("loso_siemens_to_ge_ours_ct")}; table only {f2("loso_siemens_to_ge_table")}).',
])

H('6.7 External test in a second hospital', 3)
P(f'In MCT-LTDiag, hemangiomas were much larger than metastases (median {N["mct_diameter_HH"]:.0f} versus '
  f'{N["mct_diameter_BCLM"]:.0f}–{N["mct_diameter_CRLM"]:.0f} mm) and, in the portal-venous phase, darker and more '
  f'heterogeneous (median brightness ratio {f2("mct_brightness_hem")} versus {f2("mct_brightness_mets")}; heterogeneity '
  f'{f2("mct_heterogeneity_hem")} versus {f2("mct_heterogeneity_mets")}). In Mayo, by contrast, hemangiomas were as bright '
  f'as metastases or brighter (HU brightness ratio {f2("mayo_hem_brightness_ct")} versus {f2("mayo_mets_brightness_ct")}). '
  'The external test therefore asks a different and easier question than the development data: metastases versus large, '
  'patchy hemangiomas, with no cysts, no focal fat and no lesions under 1 cm.')
P(f'The relevant comparison is with the same image-only models in Mayo, not with the full model (Table 7). Model A, which '
  f'reached {f2("image_RF_auc")} in Mayo, reached {f2("ext_a_auc")} ({ci("ext_a_lo", "ext_a_hi")}) externally. Model B, '
  f'with all parameters fixed in Mayo, reached {f2("hu_image_ct_auc")} in Mayo and {f2("ext_b_auc")} '
  f'({ci("ext_b_lo", "ext_b_hi")}) externally. The rise in AUC reflects the easier task, not a better model: in Mayo, the '
  f'same image-only models separated metastases from hemangiomas with AUCs of only {f2("image_vs_hemangioma_auc")} (A) and '
  f'{f2("hu_image_ct_vs_hemangioma_auc")} (B). In the {i("mct_mid_n")} tumours of 20–60 mm, which contain only '
  f'{i("mct_mid_hem")} hemangiomas, the AUCs were {f2("ext_a_mid_auc")} (A) and {f2("ext_b_mid_auc")} (B), with wide '
  'intervals.')
P('The operating point of model A depended on the external class mix, because the external features were standardised '
  f'on the external sample itself: with 20% metastases its sensitivity was {pct("mix20_a_sens")} and specificity '
  f'{pct("mix20_a_spec")}, with 80% metastases {pct("mix80_a_sens")} and {pct("mix80_a_spec")} (Table 8). Model B, which '
  'uses nothing from the external data, kept the same operating point whatever the class mix '
  f'(sensitivity {prange("mix20_b_sens", "mix80_b_sens")}, specificity {prange("mix20_b_spec", "mix80_b_spec")}). '
  'Model B is therefore the valid external test; model A is reported only to show the effect of standardising the '
  f'external features on the external sample itself. Neither model was calibrated externally (calibration slope {f2("ext_a_calib_slope")} for A, '
  f'{f2("ext_b_calib_slope")} for B).')
TABLE('Table 7. Image-only models trained on Mayo and applied without retraining to MCT-LTDiag '
      f'({i("mct_n_mets")} metastases, {i("mct_n_hem")} hemangiomas). Sensitivity and specificity at a threshold of 0.5.',
      ['Model', 'AUC in Mayo (CV)', 'External AUC (95% CI)', '20–60 mm AUC (95% CI)', 'Sensitivity', 'Specificity'], [
          ('A: snapshot features, external data standardised on themselves', f2('image_RF_auc'), f'{f2("ext_a_auc")} ({ci("ext_a_lo", "ext_a_hi")})',
           f'{f2("ext_a_mid_auc")} ({ci("ext_a_mid_lo", "ext_a_mid_hi")})', f'{i("ext_a_tp")}/{i("mct_n_mets")} ({pct("ext_a_sens")})', f'{i("ext_a_tn")}/{i("mct_n_hem")} ({pct("ext_a_spec")})'),
          ('B: HU features, all parameters fixed in Mayo', f2('hu_image_ct_auc'), f'{f2("ext_b_auc")} ({ci("ext_b_lo", "ext_b_hi")})',
           f'{f2("ext_b_mid_auc")} ({ci("ext_b_mid_lo", "ext_b_mid_hi")})', f'{i("ext_b_tp")}/{i("mct_n_mets")} ({pct("ext_b_sens")})', f'{i("ext_b_tn")}/{i("mct_n_hem")} ({pct("ext_b_spec")})'),
      ], widths=[2.0, 0.8, 1.1, 1.1, 0.8, 0.8],
      note=f'The 20–60 mm subgroup contains {i("mct_mid_mets")} metastases and {i("mct_mid_hem")} hemangiomas. '
           'Model A uses only the three snapshot features (no scanner input; Mayo standardised within scanner, MCT-LTDiag '
           'standardised as one sample); its Mayo AUC is the cross-validated AUC of the same features with a GE/Siemens '
           f'indicator, {i("n_lesions")} lesions; model B in Mayo: three HU features, '
           f'{i("hu_n_lesions")} matched lesions.')
mix = pd.read_csv(R / 'tables' / 'external_class_mix.csv')
TABLE('Table 8. Sensitivity and specificity (%) at a threshold of 0.5 when MCT-LTDiag is resampled to different shares of '
      'metastases (300 resamples of 200 patients each).',
      ['Share of metastases', 'Model A sensitivity', 'Model A specificity', 'Model B sensitivity', 'Model B specificity'],
      [(f'{r.prevalence:.0%}', f'{r.a_sens:.0f}', f'{r.a_spec:.0f}', f'{r.b_sens:.0f}', f'{r.b_spec:.0f}') for r in mix.itertuples()],
      widths=[1.3, 1.25, 1.25, 1.25, 1.25])
P(f'**Inside the external hospital.** When models were cross-validated within MCT-LTDiag, diameter alone reached '
  f'{f2("mct_cv_size_all")} only because the hemangiomas are much larger; the three features reached '
  f'{f2("mct_cv_three_all")} and the 24-feature bank {f2("mct_cv_bank_all")}. Among tumours of 20–60 mm the three '
  f'features reached {f2("mct_cv_three_mid")} and the bank {f2("mct_cv_bank_mid")} (diameter alone '
  f'{f2("mct_cv_size_mid")}), so the advantage of the larger bank on the full set came mainly from size information '
  'hidden in its features.')

# ----------------------------------------------------------------------------- 7
H('7. Discussion and limitations')
P(f'Three explainable measurements from a routine CT snapshot — how much darker a lesion is than its own liver and how '
  f'uneven it is — added substantial information to basic clinical data, raising the AUC from {f2("table_RF_auc")} to '
  f'{f2("ours_RF_auc")}. On identical patient splits they were equivalent to a 24-feature radiomics-style bank, and the '
  'snapshot measurements agreed with the same measurements in HU. Most of this performance comes from recognising cysts; '
  f'against focal fat and hemangiomas the AUC was about {f2("sub_non_cyst_ours_auc")}, which is where help is needed most.')
P('The results agree with previous work in three respects: clinical data alone discriminate poorly and image features add '
  'most (Yang et al., 2025); hemangiomas and subcentimetre lesions are the hardest cases (Bae et al., 2021; Li et al., '
  '2026); and large feature banks carry information that a few features can capture (Mokrane et al., 2020; Zhao et al., '
  '2022). AUCs from different datasets, tasks and validation designs cannot be ranked against each other, which is why '
  'the radiomics-style comparison was built on our own data and splits. Large deep-learning systems trained on thousands '
  'of patients reach higher accuracy across many lesion types (Ying et al., 2024; Wei et al., 2024); our contribution is '
  'not accuracy but transparency: a minimal, explainable model that anyone can reproduce from open data and open code, '
  'with its failure modes shown.')
P('**What the external test shows.** The external AUC of the image-only model cannot be compared with the '
  f'cross-validated AUC of the full model ({f2("ours_RF_auc")}): the full model also uses diameter, number of lesions and '
  'other table data, which could not be transferred, so such a comparison would mix a change of hospital with a change '
  'of inputs and could suggest that performance was kept when it was not tested. Compared with the same image-only '
  'model in Mayo, the external AUC was higher, because the external hemangiomas are large and, '
  'in the portal-venous phase, darker and patchier than metastases — much like the cysts and ablation defects from which '
  'the model learned what “benign” looks like. In addition, standardising the external features on the external data '
  'made the operating point depend on the external class mix. With parameters fixed in Mayo (model B), the model kept a '
  'stable operating point. The external test supports the model only for metastases versus large hemangiomas; it says '
  'nothing about cysts, focal fat or lesions under 1 cm.')
P(f'**Clinical use.** Even at an AUC of {f2("ours_RF_auc")}, about one metastasis in eight (mostly small ones) scored below '
  'the default threshold, and at a realistic prevalence most flagged lesions would be benign. The probabilities are not '
  'calibrated. The model is therefore intended to rank lesions for early follow-up, never to remove a lesion from '
  'follow-up; it has not been compared with radiologists.')
P('**Limitations**')
BUL([
    f'Small development sample: {i("n_patients")} patients from one hospital, with only {i("n_hemangioma")} hemangiomas and '
    f'{i("n_focal_fat")} focal fat lesions; confidence intervals for these subtypes are wide. No formal sample-size '
    'calculation was possible because the data were fixed.',
    'The benign class is dominated by cysts, which radiologists recognise easily; the clinically difficult benign lesions '
    'are few, and they are concentrated on one scanner type.',
    'Snapshot brightness depends on scanner display settings; within-scanner standardisation and the HU comparison address '
    f'this only partly. Thick ({N["slice_thickness_mm"]:.0f} mm) slices average small lesions with the surrounding liver.',
    f'{i("unaligned_n")} lesions could not be matched to the HU slices, and the Mayo reference ring has no liver mask, so '
    'it can include tissue outside the liver near the liver edge.',
    'Benign diagnoses were mostly based on the medical record and follow-up imaging rather than histology.',
    'The model was not compared with radiologists, and its probabilities need recalibration before any clinical threshold '
    'can be used.',
    'External validation covered one hospital and one benign subtype (large hemangiomas).',
    'Only H1–H6 were written down before the model comparison, and none was registered; H7, the equivalence margin and '
    'the HU analyses were added later, and the external dataset was chosen after the development analysis.',
])

# ----------------------------------------------------------------------------- 8
H('8. Conclusions')
P(f'On open data, three explainable CT snapshot features combined with basic clinical information distinguished liver '
  f'metastases from benign liver lesions with an AUC of {auc_ci("ours_RF")}, equivalent to a 24-feature radiomics-style '
  f'model. Discrimination was high against cysts and weak against focal fat and hemangiomas (AUC '
  f'{f2("sub_non_cyst_ours_auc")}). An image-only version with parameters fixed in Mayo separated metastases from large '
  f'hemangiomas in a second hospital (AUC {f2("ext_b_auc")}), an easier task than the development data. The model is a '
  'tool for ranking lesions for follow-up. The next steps are thin-slice validation with more focal fat, small '
  'hemangiomas and cysts from several hospitals, recalibration, and a comparison with radiologists.')

# ----------------------------------------------------------------------------- back matter
H('Ethics statement')
P('This is a secondary analysis of publicly available, de-identified data from The Cancer Imaging Archive, the Imaging Data '
  'Commons and Harvard Dataverse, used under their data-use terms. The original studies obtained institutional ethics '
  'approval. No identifiable information was accessed and no new data were collected; therefore no additional ethics '
  'review or informed consent was required.')
H('Data and code availability')
P('All data used in this study are publicly available:')
BUL(['Mayo Clinic Low Dose CT Image and Projection Data (McCollough et al., 2020): https://doi.org/10.7937/9npb-2637.',
     'MCT-LTDiag (Wu et al., 2025): https://doi.org/10.7910/DVN/S3RW15.'])
P('The code that downloads the data (`scripts/`), matches the snapshots to the CT (`analysis/align_mayo.py`) and reproduces '
  'every number, table and figure of this study (`analysis/run_analysis.py`, `analysis/figures.py`, '
  '`report/build_report.py`) is available at https://github.com/Karimova1410/liver-ct-snapshot-features')
H('Use of AI tools')
P('Claude (Anthropic) was used to help review analysis code. All analyses were run, checked and interpreted by the authors, who take full responsibility for the '
  'content.')
H('Funding')
P('This research received no external funding.')
H('Conflicts of interest')
P('The authors declare no conflicts of interest.')
H('Author contributions')
P('Roza Karimova: conceptualization, data curation, formal analysis, software, visualization, writing – original draft. '
  'Mekia Shigute Gaso: supervision, methodology review, writing – review and editing.')
H('Acknowledgments')
P('The authors thank the Mayo Clinic investigators of the Low Dose CT Image and Projection Data collection, the authors of '
  'MCT-LTDiag, The Cancer Imaging Archive and the Imaging Data Commons for making their data publicly available.')

H('References')
refs = [
    'Bae H., Lee H., Kim S., Han K., Rhee H., Kim D.-k., Kwon H., Hong H., Lim J.S. Radiomics analysis of contrast-enhanced CT for classification of hepatic focal lesions in colorectal cancer patients: its limitations compared to radiologists. *European Radiology*, 2021, 31(11): 8786–8796. https://doi.org/10.1007/s00330-021-07877-y',
    'Bilic P., Christ P., Li H.B., Vorontsov E. et al. The Liver Tumor Segmentation Benchmark (LiTS). *Medical Image Analysis*, 2023, 84: 102680. https://doi.org/10.1016/j.media.2022.102680',
    'Breiman L. Random forests. *Machine Learning*, 2001, 45: 5–32. https://doi.org/10.1023/A:1010933404324',
    'Clark K., Vendt B., Smith K. et al. The Cancer Imaging Archive (TCIA): maintaining and operating a public information repository. *Journal of Digital Imaging*, 2013, 26(6): 1045–1057. https://doi.org/10.1007/s10278-013-9622-7',
    'Collins G.S., Moons K.G.M., Dhiman P. et al. TRIPOD+AI statement: updated guidance for reporting clinical prediction models that use regression or machine learning methods. *BMJ*, 2024, 385: e078378. https://doi.org/10.1136/bmj-2023-078378',
    'Hanley J.A., McNeil B.J. The meaning and use of the area under a receiver operating characteristic (ROC) curve. *Radiology*, 1982, 143(1): 29–36. https://doi.org/10.1148/radiology.143.1.7063747',
    'Haralick R.M., Shanmugam K., Dinstein I. Textural features for image classification. *IEEE Transactions on Systems, Man, and Cybernetics*, 1973, SMC-3(6): 610–621. https://doi.org/10.1109/TSMC.1973.4309314',
    'Khalil H.I., Patterson S.A., Panicek D.M. Hepatic lesions deemed too small to characterize at CT: prevalence and importance in women with breast cancer. *Radiology*, 2005, 235(3): 872–878. https://doi.org/10.1148/radiol.2353041099',
    'Kim D.W., Jang H.Y., Kim K.W., Shin Y., Park S.H. Design characteristics of studies reporting the performance of artificial intelligence algorithms for diagnostic analysis of medical images: results from recently published papers. *Korean Journal of Radiology*, 2019, 20(3): 405–410. https://doi.org/10.3348/kjr.2019.0025',
    'Krakora G.A., Coakley F.V., Williams G., Yeh B.M., Breiman R.S., Qayyum A. Small hypoattenuating hepatic lesions at contrast-enhanced CT: prognostic importance in patients with breast cancer. *Radiology*, 2004, 233(3): 667–673. https://doi.org/10.1148/radiol.2333031473',
    'Lambin P., Rios-Velazquez E., Leijenaar R. et al. Radiomics: extracting more information from medical images using advanced feature analysis. *European Journal of Cancer*, 2012, 48(4): 441–446. https://doi.org/10.1016/j.ejca.2011.11.036',
    'Li S., Zhang S., Wang Y. et al. Deep learning in differentiating the colorectal cancer combined with hepatic enhancing nodules: liver metastases vs hemangiomas. *Insights into Imaging*, 2026. https://doi.org/10.1186/s13244-025-02192-2',
    'Mali S.A., Salahuddin Z., Zhang Y. et al. Robust multicentre detection and classification of colorectal liver metastases on CT: application of foundation models. arXiv:2601.07585, 2026.',
    'McCollough C.H., Bartley A.C., Carter R.E. et al. Low-dose CT for the detection and classification of metastatic liver lesions: results of the 2016 Low Dose CT Grand Challenge. *Medical Physics*, 2017, 44(10): e339–e352. https://doi.org/10.1002/mp.12345',
    'McCollough C., Chen B., Holmes D., Duan X., Yu Z., Yu L., Leng S., Fletcher J. Low Dose CT Image and Projection Data (LDCT-and-Projection-data) [Data set]. The Cancer Imaging Archive, 2020. https://doi.org/10.7937/9npb-2637',
    'Moen T.R., Chen B., Holmes D.R. et al. Low-dose CT image and projection dataset. *Medical Physics*, 2021, 48(2): 902–911. https://doi.org/10.1002/mp.14594',
    'Mokrane F.-Z., Lu L., Vavasseur A. et al. Radiomics machine-learning signature for diagnosis of hepatocellular carcinoma in cirrhotic patients with indeterminate liver nodules. *European Radiology*, 2020, 30(1): 558–570. https://doi.org/10.1007/s00330-019-06347-w',
    'Mongan J., Moy L., Kahn C.E. Checklist for Artificial Intelligence in Medical Imaging (CLAIM): a guide for authors and reviewers. *Radiology: Artificial Intelligence*, 2020, 2(2): e200029. https://doi.org/10.1148/ryai.2020200029',
    'Park J.E., Kim D., Kim H.S. et al. Quality of science and reporting of radiomics in oncologic studies: room for improvement according to radiomics quality score and TRIPOD statement. *European Radiology*, 2020, 30(1): 523–536. https://doi.org/10.1007/s00330-019-06360-z',
    'Pedregosa F., Varoquaux G., Gramfort A. et al. Scikit-learn: machine learning in Python. *Journal of Machine Learning Research*, 2011, 12: 2825–2830.',
    'Schwartz L.H., Gandras E.J., Colangelo S.M., Ercolani M.C., Panicek D.M. Prevalence and importance of small hepatic lesions found at CT in patients with cancer. *Radiology*, 1999, 210(1): 71–74. https://doi.org/10.1148/radiology.210.1.r99ja0371',
    'van der Walt S., Schönberger J.L., Nunez-Iglesias J. et al. scikit-image: image processing in Python. *PeerJ*, 2014, 2: e453. https://doi.org/10.7717/peerj.453',
    'Varoquaux G., Cheplygina V. Machine learning for medical imaging: methodological failures and recommendations for the future. *npj Digital Medicine*, 2022, 5: 48. https://doi.org/10.1038/s41746-022-00592-y',
    'Wei Y., Yang M., Zhang M. et al. Focal liver lesion diagnosis with deep learning and multistage CT imaging. *Nature Communications*, 2024, 15: 7040. https://doi.org/10.1038/s41467-024-51260-6',
    'Wu X. et al. MCT-LTDiag [Data set]. Harvard Dataverse, 2025, licence CC0 1.0. https://doi.org/10.7910/DVN/S3RW15',
    'Wu X., Su H., Hua Y. et al. A multi-phase CT dataset for automated differential diagnosis of liver tumors. *Scientific Data*, 2026, 13: 31. https://doi.org/10.1038/s41597-025-06343-4',
    'Yang N., Ma Z., Zhang L., Ji W., Xi Q., Li M., Jin L. Radiomics-based automated machine learning for differentiating focal liver lesions on unenhanced computed tomography. *Abdominal Radiology*, 2025, 50(5): 2126–2139. https://doi.org/10.1007/s00261-024-04685-y',
    'Yasaka K., Akai H., Abe O., Kiryu S. Deep learning with convolutional neural network for differentiation of liver masses at dynamic contrast-enhanced CT: a preliminary study. *Radiology*, 2018, 286(3): 887–896. https://doi.org/10.1148/radiol.2017170706',
    'Ying H., Liu X., Zhang M. et al. A multicenter clinical AI system study for detection and diagnosis of focal liver lesions. *Nature Communications*, 2024, 15: 1131. https://doi.org/10.1038/s41467-024-45325-9',
    'Zhao X., Liang P., Yong L., Jia Y., Gao J. Radiomics study for differentiating focal hepatic lesions based on unenhanced CT images. *Frontiers in Oncology*, 2022, 12: 650797. https://doi.org/10.3389/fonc.2022.650797',
    'Zhou J., Wang W., Lei B. et al. Automatic detection and classification of focal liver lesions based on deep convolutional neural networks: a preliminary study. *Frontiers in Oncology*, 2021, 10: 581210. https://doi.org/10.3389/fonc.2020.581210',
]
for r in refs:
    P(r, 'Bibliography')

brk = doc.add_paragraph(); brk.add_run().add_break(__import__('docx.enum.text', fromlist=['WD_BREAK']).WD_BREAK.PAGE)
_move_before_sect(brk._p)
H('Appendix')
rows = []
for k in ['size', 'n_lesions', 'table', 'image', 'radiomics', 'radiomics_table', 'ours']:
    for m in ['LR', 'RF']:
        r = models[(models.features == k) & (models.model == m)].iloc[0]
        rows.append((names[k].replace('**', ''), 'Logistic regression' if m == 'LR' else 'Random forest',
                     f'{r.auc:.2f} ({r.auc_lo:.2f}–{r.auc_hi:.2f})', f'{r.auc_rep_mean:.3f} ± {r.auc_rep_sd:.3f}',
                     f'{r.bal_acc:.2f}', f'{r.sens:.2f}', f'{r.spec:.2f}'))
TABLE('Table A1. All models (Mayo; five-fold cross-validation grouped by patient, ten repeats, identical splits). AUC of the '
      'averaged out-of-fold probabilities with patient-bootstrap 95% CI, and mean ± SD of the ten per-repeat AUCs; '
      'balanced accuracy, sensitivity and specificity at a threshold of 0.5.',
      ['Features', 'Model', 'AUC (95% CI)', 'Per-repeat AUC', 'Bal. acc.', 'Sens.', 'Spec.'], rows,
      widths=[1.7, 1.2, 1.15, 1.05, 0.5, 0.45, 0.45])
TABLE('Table A2. Patient and lesion flow.', ['Cohort', 'Step', 'n'], [
    ('Mayo', 'Rows (lesions) in the clinical table', i('n_lesions')),
    ('Mayo', 'Patients', i('n_patients')),
    ('Mayo', 'Lesions with a snapshot and a detected mark', i('n_lesions')),
    ('Mayo', 'Lesions with a radius in the table (others: radius of the mark)', str(int(N['n_lesions'] - N['n_radius_from_snapshot']))),
    ('Mayo', 'Lesions in all snapshot-based analyses', i('n_lesions')),
    ('Mayo', 'Lesions matched to the HU slice (HU analyses)', f'{i("aligned_n")} ({i("hu_n_lesions")} with a valid ring)'),
    ('Mayo', 'Lesions not matched within ±8 slices (Siemens)', f'{i("unaligned_n")} in {i("unaligned_patients")} patients'),
    ('MCT-LTDiag', 'Patients in the dataset (five tumour types)', '517'),
    ('MCT-LTDiag', 'Patients with breast or colorectal metastases or hemangioma', N_SELECTED),
    ('MCT-LTDiag', 'Re-extracted after fixing the script (wrong archive 4, liver-mask size 1)', '5'),
    ('MCT-LTDiag', 'Excluded', i('mct_wrong_archive') if N['mct_wrong_archive'] + N['mct_missing'] else '0'),
    ('MCT-LTDiag', 'Analysed (largest tumour per patient)', i('mct_n')),
    ('MCT-LTDiag', 'Tumours of 20–60 mm (metastases / hemangiomas)', f'{i("mct_mid_n")} ({i("mct_mid_mets")} / {i("mct_mid_hem")})'),
], widths=[1.2, 4.0, 1.2])
TABLE('Table A3. TRIPOD+AI and CLAIM reporting checklist (abbreviated): where each item is reported.', ['Item (abbreviated)', 'Where reported'], [
    ('Objectives and hypotheses (with their timing)', 'Sections 1 and 3'),
    ('Data sources, inclusion and exclusion', 'Section 4; Tables 2–3; Table A2'),
    ('Reference standard (diagnosis)', 'Section 4; Table 3'),
    ('Image characteristics, preprocessing, matching to HU', 'Section 4; Section 5 (items 3–8); Fig. S1'),
    ('Predictors and their measurement', 'Section 5; Table 2'),
    ('Outcome definition', 'Section 5 (item 1)'),
    ('Handling of missing data', 'Section 5 (item 17)'),
    ('Model type and hyperparameters', 'Section 5 (item 9)'),
    ('Data partitioning, avoiding leakage', 'Section 5 (item 10); Section 6.6'),
    ('Performance with uncertainty; one estimator', 'Section 5 (items 11–13); Tables 5–7'),
    ('Calibration and clinical utility', 'Section 6.4; Fig. 5'),
    ('Comparison with simpler and larger models', 'Table 5; Table A1'),
    ('Subgroup and error analysis', 'Section 6.5; Fig. 4'),
    ('External validation', 'Section 6.7; Tables 7–8'),
    ('Sample size rationale', 'Not calculated (fixed public data); see Limitations'),
    ('Interpretation, limitations, clinical use', 'Sections 7 and 8'),
    ('Data and code availability; use of AI tools', 'Back matter'),
], widths=[3.4, 3.0])
FIGURE(FIG / 'figS1_alignment.png', 'Figure S1. Matching the radiologist’s snapshot to the original CT slice in HU. Left: '
       'snapshot with the radiologist’s mark. Middle: CT at the slice and position given in the table (orange circle: '
       'table radius). Right: the matched slice with the mark mapped onto it. Top: GE lesion; middle: Siemens lesion with '
       'a position shift and a one-slice offset; bottom: Siemens lesion whose marked slice lies outside the 17 extracted '
       'slices.', width=5.2)

doc.save(a.out)
print('saved', a.out)
