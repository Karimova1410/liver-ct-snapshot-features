# Liver lesions on CT: three explainable snapshot features

Code for the report *Three Explainable CT Snapshot Features Added to Routine Clinical Data Distinguish Liver
Metastases from Benign Liver Lesions: Development on Open Data and External Testing in a Second Hospital*.
Every number, table and figure in the report is produced by the scripts below from public data.

## Data (not included; download yourself)

| Data | Where | Put in `DATA_DIR` |
|---|---|---|
| Mayo clinical table and snapshots | TCIA, *LDCT-and-Projection-data*, doi:10.7937/9npb-2637 | `Abdomen_v11*.xlsx`, `CR_Abdomen*.zip` |
| Mayo full-dose CT in HU | Imaging Data Commons (`scripts/mayo_hu_extract.py`, run in Colab) | `more_data/` (`mayo_hu.csv`, `mayo_hu/`) |
| MCT-LTDiag (external) | Harvard Dataverse, doi:10.7910/DVN/S3RW15, CC0 (`scripts/mct_extract.py`, run in Colab) | `MCT_extract/` |
| Optional corrections | `colab/Redownload_fixes_colab.ipynb` | `MCT_extract_fix/`, `mayo_hu_fix/` (merged automatically) |

Files are found anywhere inside `DATA_DIR` (searched recursively).

## Run

```
pip install -r requirements.txt
python -I analysis/align_mayo.py   --data DATA_DIR --out results    # match snapshots to HU slices (~3 min)
python -I analysis/run_analysis.py --data DATA_DIR --out results    # all numbers and tables (~25 min first time)
python -I analysis/figures.py      --data DATA_DIR --results results
python -I report/build_report.py   --original Liver_Research_Report.docx --results results \
                                   --out report/Liver_Research_Report_v2.docx
```

`run_analysis.py` calls `align_mayo.py` itself if `results/mayo_alignment.csv` is missing. Cross-validated
predictions are cached in `results/cache/`; delete that folder to recompute everything. Random seeds are fixed.

## Outputs

* `results/numbers.json` - every number quoted in the report (the report builder reads only this file).
* `results/tables/` - model comparison, operating points, subgroups, class-mix analysis, decision curve.
* `results/figures/` - figures as PNG (Word) and PDF (LaTeX).
* `results/mayo_alignment.csv` - per-lesion match of snapshot to CT (score, slice offset, shift, HU features).

## Layout

```
analysis/common.py        table loading, mark detection, feature definitions (snapshot and HU)
analysis/align_mayo.py    snapshot -> CT slice matching
analysis/run_analysis.py  all statistics
analysis/figures.py       all figures
report/build_report.py    Word report from numbers.json + figures
scripts/                  data extraction (Colab): mct_extract.py, mayo_hu_extract.py, limt_extract.py (not used)
colab/                    notebook to re-download the cases affected by the extraction errors
CHANGES.md                what changed from the first version and why
```
