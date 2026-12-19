# Changes from version 1 of the report

## Errors found and fixed

| Problem in v1 | Fix in v2 |
|---|---|
| `mct_extract.py` matched archives by substring, so 230218a1, 230312a1, 230408a1 and 230525c1 got another patient's archive (e.g. 230218a10.tar). The paper said "the download returned another patient's archive". | Exact case-ID matching; `--cases` / `--redo` options. The 5 cases were re-extracted (`MCT_extract_fix/`); all 314 patients are now analysed. |
| 240504e30 stopped on a liver mask with fewer slices than the image. | Liver mask skipped when its size differs; case kept. |
| Mayo HU crops taken at the table slice/position missed many Siemens lesions (table slice and position are often off; 26 crops landed in the lung). | `analysis/align_mayo.py` matches each radiologist snapshot to the CT slices: 329/361 lesions matched. The 10 unmatched Siemens patients were re-extracted with 17 slices (`mayo_hu_fix/`), but their 32 lesions were still not found; they are excluded from the HU analyses only. |
| Two AUC estimators mixed (table: mean of per-repeat AUCs; CIs/differences: AUC of averaged probabilities; "+0.14" was a bootstrap mean). Hence 0.75 vs 0.76 between text and figure. | One estimator everywhere: AUC of averaged out-of-fold probabilities, CIs and paired differences by patient bootstrap on the same probabilities. Per-repeat mean +/- SD in Table A1. |
| The notebook did not contain the 100 random splits, subgroup CIs, larger-half AUC, or Figures 3-4, although the paper said it reproduced every number. | `run_analysis.py` + `figures.py` produce every number (`numbers.json`) and figure; the report is built from them. |
| Paper said H5-H7 were written in the notebook before the model comparison; the notebook had H5 = "AUC >= 0.85" and no H7. | Section 3 lists the original H1-H6 and states that H7, the equivalence margin and the HU analyses were added later. |
| Ring described as "2 mm outside" (MCT) / "just outside" (Mayo). | Exact definitions from the code. |
| Size in pixels (pixel spacing differs between patients); 24 missing radii set to the median with a flag. | Diameter in mm from DICOM pixel spacing; missing radii from the radiologist's mark (r = 0.95 with the table radius). |
| External AUC (image-only model) compared with the full model's Mayo AUC; conclusion "keeps its performance". | Compared with the same image-only model in Mayo (0.81); the rise is explained by the easier external task. |
| External features standardised on the external data themselves (operating point depends on class mix). | Model B: HU features, all parameters fixed in Mayo; class-mix resampling shows A drifts, B is stable. |
| Lesion-level tests for H1/H3 ignored clustering. | GEE with exchangeable correlation; H3 no longer significant (p = 0.09). |
| "3 features = 24" claimed from a non-significant difference. | Equivalence test, margin +/-0.05 (post hoc, stated). |
| No calibration, decision curve, PPV/NPV at realistic prevalence, CIs for sensitivity/specificity. | All added (Fig. 5, Table 6). |
| Headline AUC dominated by cysts. | Non-cyst benign subgroup reported (AUC 0.77) in abstract and conclusions. |
| Novelty claim "no study applied a model unchanged to a second hospital". | Rewritten; recent multicentre studies (LiAIDS, LiLNet, Li et al. 2026, Mali et al. 2026) added. |
| Yasaka 2018 pages 899-908. | 887-896. |

## Effect on the main results

Using diameter in mm instead of pixels made the table data more informative: table-only AUC 0.79 (v1: 0.75),
our model 0.92 (v1: 0.90), radiomics-style bank + table 0.92 (v1: 0.89). External: model A 0.89 (unchanged),
model B (fixed parameters) 0.89; all 314 external patients after the re-extraction.

## Still to do by the authors

* Optional: download the full series of the 10 unmatched Siemens patients to find their marked slices.
* Repository link + Zenodo DOI; confirm the "Use of AI tools" statement; ethics exemption number if available.
* Check: Wu et al. Sci Data year/volume; Mokrane 2020 volume/pages; Kim 2019 DOI.
* Port the text to Overleaf if LaTeX is the submission format (the old `main.tex` is out of date).

# Changes after the review (19 Dec 2026) - report v3

`report/build_report.py` now writes the reviewed text; build with
`python -I report/build_report.py --original <Liver_Research_Report_v2.docx> --results results --out report/Liver_Research_Report_v3.docx`.

* Shorter title; affiliation adds "Faculty of Engineering and Informatics".
* Abstract: external result reported for model B only (Mayo AUC 0.79, external 0.89).
* External test: "5 patients selected" -> 314. Cause: with `MCT_extract_fix/` present, `mct_cases_selected` counted only the
  re-extracted cases. `run_analysis.py` now counts all selected cases; `build_report.py` guards against the old value.
* No version-history wording ("first version of this report", "revision"); "report" -> "study".
* Model A is described as it is fitted: three snapshot features, no scanner input (its Mayo CV AUC includes a GE/Siemens indicator; see Table 7 note).
* Table 1 shows the 10 key studies; McCollough 2017 and Mali 2026 are now cited in the text; Hanley and McNeil 1982 cited.
* References: Kim 2019 DOI, Mokrane 2020 volume/pages, Wu et al. Sci Data -> 2026 (dataset 2025); ethics placeholder removed.
* Diameter AUC: 0.72 for diameter itself, 0.71 for the cross-validated random forest; "specificity 96%-96%" -> "96%".
* Old files of the connected folder (before this update) are kept in `_old_version_2026-12-16/`.
