"""Align every Mayo lesion to the original CT slice in Hounsfield units, using the radiologist's snapshot.

Why: the slice number in the Mayo table does not always match the downloaded full-dose series
(on Siemens it is often off by one slice, for some patients by more), so a crop taken at the table
position can miss the lesion. The JPEG snapshot shows exactly the slice and spot the radiologist
marked, so we find, for each lesion, which CT slice (of the slices extracted around the table slice)
and which position/scale reproduce the snapshot (normalised cross-correlation, mark inpainted).

Output: results/mayo_alignment.csv - per lesion: match score, slice offset, position shift,
        lesion radius in CT pixels and mm, and the three features + HU contrast on the matched slice
        (computed exactly like the MCT-LTDiag features, see common.ct_features).

Usage: python -I analysis/align_mayo.py --data DATA_DIR --out results [--limit N]
DATA_DIR must contain 'Abdomen_v11*.xlsx', 'CR_Abdomen*.zip' and the folder more_data/ (mayo_hu.csv, mayo_hu/);
an optional folder mayo_hu_fix/ (from scripts/mayo_hu_extract.py --out mayo_hu_fix) replaces those patients.
"""
import argparse
import glob
import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Snapshots, ct_features, find_mark, load_mayo_hu_index, load_table, mark_geometry, window_hu  # noqa: E402

SCALE_RANGE = np.arange(0.85, 1.36, 0.04)   # relative to snapshot width / 512
SEARCH_MARGIN = 140          # snapshot pixels around the expected position
MIN_SCORE = 0.80             # below this the snapshot slice is not among the extracted slices
                             # (scores are bimodal: 327 of 361 lesions >= 0.90, the rest mostly < 0.60)


def inpaint_mark(rgb, mark):
    gray = rgb.mean(axis=2).astype(np.uint8)
    m = cv2.dilate(mark.astype(np.uint8), np.ones((5, 5), np.uint8))
    return cv2.inpaint(gray, m, 3, cv2.INPAINT_TELEA).astype(np.float32)


def match(snap, crop, s, centre, margin):
    """Best normalised cross-correlation of the crop scaled by s inside a window of the snapshot."""
    size = int(round(crop.shape[0] * s))
    tmpl = cv2.resize(crop, (size, size), interpolation=cv2.INTER_LINEAR)
    cx, cy = centre
    x0, y0 = int(cx - size / 2 - margin), int(cy - size / 2 - margin)
    x1, y1 = x0 + size + 2 * margin, y0 + size + 2 * margin
    pad = max(0, -x0, -y0, x1 - snap.shape[1], y1 - snap.shape[0])
    src = cv2.copyMakeBorder(snap, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0) if pad else snap
    region = src[y0 + pad:y1 + pad, x0 + pad:x1 + pad]
    res = cv2.matchTemplate(region, tmpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    return score, x0 + loc[0], y0 + loc[1]


def align_one(snap, crops, valid, centre, scale_hint):
    best = (-1, None, None, None, None)
    scales = scale_hint * SCALE_RANGE
    # coarse search at half resolution
    half = cv2.resize(snap, (snap.shape[1] // 2, snap.shape[0] // 2), interpolation=cv2.INTER_AREA)
    for j in range(len(crops)):
        if not valid[j]:
            continue
        for s in scales:
            sc, x, y = match(half, crops[j], s / 2, (centre[0] / 2, centre[1] / 2), SEARCH_MARGIN // 2)
            if sc > best[0]:
                best = (sc, j, s, 2 * x, 2 * y)
    _, j0, s0, _, _ = best
    # refine scale at full resolution for every slice (the slice choice is made at full resolution)
    best = (-1, None, None, None, None)
    scores_by_slice = np.full(len(crops), np.nan)
    for j in range(len(crops)):
        if not valid[j]:
            continue
        for s in np.arange(s0 - 0.04 * scale_hint, s0 + 0.041 * scale_hint, 0.01 * scale_hint):
            sc, x, y = match(snap, crops[j], s, centre, SEARCH_MARGIN)
            scores_by_slice[j] = np.nanmax([scores_by_slice[j], sc])
            if sc > best[0]:
                best = (sc, j, s, x, y)
    return best, scores_by_slice


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', required=True)
    ap.add_argument('--out', default='results')
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    data, out = Path(a.data), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    df, _ = load_table(glob.glob(str(data / '**' / 'Abdomen_v11*.xlsx'), recursive=True)[0])
    snaps = Snapshots(glob.glob(str(data / '**' / 'CR_Abdomen*.zip'), recursive=True)[0])
    meta = load_mayo_hu_index(data)
    df = df.merge(meta[['key', 'path', 'path_base', 'pixel_mm', 'slice_mm']], on='key', how='left')
    if a.limit:
        df = df.head(a.limit)

    rows = []
    for i, r in enumerate(df.itertuples(), 1):
        rgb = snaps.rgb(r.key)
        mark = find_mark(rgb, r.scanner)
        geo = mark_geometry(mark)
        snap = inpaint_mark(rgb, mark)
        # try every extraction of this lesion (re-extracted wider stack and the original 5-slice crop); keep the best
        best_try = None
        for path in [r.path] + ([r.path_base] if isinstance(r.path_base, str) else []):
            d = np.load(path)
            crops_ = [window_hu(h).astype(np.float32) for h in d['hu']]
            res_ = align_one(snap, crops_, d['instances'] >= 0, (geo['cx'], geo['cy']), snap.shape[1] / 512)
            if best_try is None or res_[0][0] > best_try[0][0][0]:
                best_try = (res_, d, crops_, path)
        ((score, j, s, tlx, tly), by_slice), d, crops, used_path = best_try
        hu, inst = d['hu'], d['instances']
        c0, r0 = [int(v) for v in d['origin']]
        valid = inst >= 0
        # lesion centre and interior mapped from the snapshot into the matched crop
        u, v = (geo['cx'] - tlx) / s, (geo['cy'] - tly) / s
        M = np.float32([[1 / s, 0, -tlx / s], [0, 1 / s, -tly / s]])
        lesion = cv2.warpAffine(geo['inside'].astype(np.float32), M, (hu.shape[2], hu.shape[1])) > 0.5
        r_ct = geo['r_line'] / s
        # second stage: choose the slice by the similarity of the area around the lesion only
        # (neighbouring slices overlap, so the whole-crop score barely separates them)
        snap_ct = cv2.warpAffine(snap, M, (hu.shape[2], hu.shape[1]))
        yy, xx = np.mgrid[:hu.shape[1], :hu.shape[2]]
        local = np.hypot(xx - u, yy - v) <= 3 * r_ct + 8
        local_scores = np.full(len(crops), np.nan)
        for k in range(len(crops)):
            if valid[k] and local.sum() > 20:
                a_, b_ = snap_ct[local], crops[k][local]
                if a_.std() > 0 and b_.std() > 0:
                    local_scores[k] = np.corrcoef(a_, b_)[0, 1]
        j_global = j
        if np.isfinite(local_scores).any():
            j = int(np.nanargmax(local_scores))
        if lesion.sum() < 3:
            yy, xx = np.mgrid[:hu.shape[1], :hu.shape[2]]
            lesion = np.hypot(xx - u, yy - v) <= max(1.5, 0.8 * r_ct)
        mid = len(crops) // 2
        row = {'key': r.key, 'patient': r.patient, 'lesion': r.lesion, 'scanner': r.scanner, 'diagnosis': r.diagnosis,
               'n_slices_extracted': len(crops), 'crop_file': os.path.basename(os.path.dirname(os.path.dirname(used_path))),
               'match_score': score, 'slice_offset': j - mid, 'slice_offset_global': j_global - mid,
               'local_score': local_scores[j] if np.isfinite(local_scores).any() else np.nan, 'scale': s,
               'score_by_slice': ' '.join(f'{v:.3f}' for v in by_slice),
               'shift_x_px': c0 + u - r.x, 'shift_y_px': r0 + v - r.y,
               'r_snapshot_ct_px': r_ct, 'R_table_px': r.R_table_px, 'pixel_mm': r.pixel_mm,
               'aligned': int(score >= MIN_SCORE)}
        row.update(ct_features(hu[j].astype(float), lesion, r.pixel_mm, value_prefix='ct_'))
        rows.append(row)
        if i % 25 == 0:
            print(f'{i}/{len(df)}', flush=True)
    res = pd.DataFrame(rows)
    res.to_csv(out / 'mayo_alignment.csv', index=False)
    print('aligned:', res.aligned.sum(), 'of', len(res))
    print(pd.crosstab(res.scanner, res.slice_offset.where(res.aligned == 1, 99)))


if __name__ == '__main__':
    main()
