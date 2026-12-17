"""Shared helpers: loading the Mayo table, finding the radiologist's mark, and measuring features.

The snapshot measurement is the same as in the original notebook (Liver_spots_analysis.ipynb),
so the snapshot features of the paper are unchanged.
"""
import io
import re
import zipfile

import numpy as np
import pandas as pd
from scipy import ndimage, stats
from skimage.feature import graycomatrix, graycoprops

DIAGNOSIS = {200: 'Metastasis', 201: 'Cyst', 202: 'Hemangioma', 203: 'Focal fat', 212: 'Ablation defect'}
SEGMENT = {102: 'I', 103: 'II', 104: 'III', 105: 'IV', 106: 'V', 107: 'VI', 108: 'VII', 109: 'VIII'}
# columns that record how the diagnosis was confirmed: never used as inputs (label leakage)
ANSWER_COLUMNS = ['Histology', 'Progression', 'Response_to_Therapy', 'Stable_>6m', 'Similar_Proven_Lesion',
                  'Resection_or_Biopsy']
WINDOW = (40.0, 400.0)  # abdominal window, level / width in HU


def load_table(xlsx):
    """One row per lesion. Returns (df, raw)."""
    raw = pd.read_excel(xlsx, sheet_name='Abdomen', header=1)
    loc = raw['Location_(Pixel Coordinates)'].astype(str)
    xyz = loc.str.extract(r'C\s*([\d.]+)\s+([\d.]+)\s+(\d+)').astype(float)
    df = pd.DataFrame({
        'patient': raw['Case'],
        'lesion': raw['Lesion ID'].astype(int),
        'age': raw['Age_(years)'].astype(str).str[:3].astype(float),
        'R_table_px': loc.str.extract(r'R\s*([\d.]+)')[0].astype(float),
        'x': xyz[0], 'y': xyz[1], 'slice': xyz[2],
        'scanner': raw['Manufacturer'],
        'dose': raw['SSDE_(mGy)'],
        'segment': raw['Anatomic_Location'].map(SEGMENT),
        'diagnosis': raw['Diagnosis'].map(DIAGNOSIS),
        'series_uid': raw['SeriesUID'],
        'complete_diagnosis': raw['Complete_Diagnosis'],
    })
    df['metastasis'] = (df['diagnosis'] == 'Metastasis').astype(int)
    df['n_lesions'] = df.groupby('patient')['patient'].transform('size')
    df['key'] = df['patient'] + '_' + df['lesion'].astype(str)
    return df, raw


def primary_cancer(text):
    text = str(text).lower()
    for word, name in [('breast', 'Breast'), ('colo', 'Colorectal'), ('lung', 'Lung'), ('pancrea', 'Pancreas'),
                       ('neuroendocrine', 'Neuroendocrine'), ('chol', 'Bile duct')]:
        if word in text:
            return name
    return 'Other'


class Snapshots:
    """Reads the radiologist's JPEG snapshots straight from the zip archive."""

    def __init__(self, zip_path):
        self.zf = zipfile.ZipFile(zip_path)
        self.names = {re.sub(r'\.jpe?g$', '', n.split('/')[-1], flags=re.I).upper(): n
                      for n in self.zf.namelist() if n.lower().endswith(('.jpg', '.jpeg'))}

    def rgb(self, key):
        from PIL import Image
        name = self.names[key.upper()]
        return np.asarray(Image.open(io.BytesIO(self.zf.read(name))).convert('RGB')).astype(float)


def find_mark(rgb, scanner):
    """Pixels of the radiologist's mark: yellow on GE, pale green on Siemens. Keeps the biggest contour."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    if scanner == 'GE':
        mark = ((r + g) / 2 - b > 22) & (r > 110) & (g > 110) & (np.abs(r - g) < 30)
    else:
        mark = (g - np.maximum(r, b) > 12)
    blobs, n = ndimage.label(ndimage.binary_dilation(mark, iterations=2))
    sizes = ndimage.sum(mark, blobs, range(1, n + 1))
    return mark & (blobs == np.argmax(sizes) + 1)


def mark_geometry(mark):
    """Centre, radius of the drawn line, outer edge of the line, lesion interior and whether the contour was closed."""
    line = ndimage.binary_dilation(mark, iterations=2)
    ys, xs = np.nonzero(mark)
    cx, cy = xs.mean(), ys.mean()
    d = np.hypot(xs - cx, ys - cy)
    r_line, r_out = np.median(d), np.percentile(d, 95) + 3
    inside = ndimage.binary_fill_holes(line) & ~line
    closed = inside.sum() >= 10
    if not closed:
        Y, X = np.mgrid[:mark.shape[0], :mark.shape[1]]
        inside = (np.hypot(X - cx, Y - cy) <= 0.8 * r_line) & ~line
    return {'cx': cx, 'cy': cy, 'r_line': r_line, 'r_out': r_out, 'line': line, 'inside': inside, 'closed': closed}


def first_order(values, prefix, value_range=(0, 255)):
    hist, _ = np.histogram(values, bins=32, range=value_range)
    p = hist / max(hist.sum(), 1)
    p = p[p > 0]
    return {f'{prefix}_mean': values.mean(), f'{prefix}_sd': values.std(), f'{prefix}_median': np.median(values),
            f'{prefix}_p10': np.percentile(values, 10), f'{prefix}_p90': np.percentile(values, 90),
            f'{prefix}_skew': stats.skew(values) if len(values) > 2 else 0,
            f'{prefix}_kurt': stats.kurtosis(values) if len(values) > 3 else 0,
            f'{prefix}_entropy': -(p * np.log2(p)).sum(), f'{prefix}_energy': (p ** 2).sum()}


def texture(gray, cx, cy, radius, fill):
    h = max(2, int(0.6 * radius))
    crop = gray[int(cy) - h:int(cy) + h + 1, int(cx) - h:int(cx) + h + 1].copy()
    crop[np.isnan(crop)] = fill
    levels = np.clip(crop / 8, 0, 31).astype(np.uint8)
    glcm = graycomatrix(levels, [1], [0, np.pi / 4, np.pi / 2, 3 * np.pi / 4], levels=32, symmetric=True, normed=True)
    return {f'glcm_{k}': graycoprops(glcm, k).mean()
            for k in ['contrast', 'dissimilarity', 'homogeneity', 'energy', 'correlation', 'ASM']}


def snapshot_features(rgb, scanner):
    """Three snapshot features + 24-feature radiomics-style bank, exactly as in the original notebook."""
    mark = find_mark(rgb, scanner)
    gray = rgb.mean(axis=2)
    geo = mark_geometry(mark)
    line, inside = geo['line'], geo['inside']
    eroded = ndimage.binary_erosion(inside, iterations=1)
    if eroded.sum() >= 10:
        inside = eroded
    Y, X = np.mgrid[:gray.shape[0], :gray.shape[1]]
    dist = np.hypot(X - geo['cx'], Y - geo['cy'])
    width = max(8.0, 0.8 * geo['r_line'])
    ring = (dist >= geo['r_out']) & (dist <= geo['r_out'] + width) & ~line & (gray > 40) & (gray < 235)
    if ring.sum() < 20:
        ring = (dist >= geo['r_out']) & (dist <= geo['r_out'] + 2 * width) & ~line & (gray > 40) & (gray < 235)
    spot, liver_px = gray[inside], gray[ring]
    liver = np.median(liver_px)
    out = {'inside_px': int(inside.sum()), 'closed_contour': int(geo['closed']), 'snap_r_line': geo['r_line'],
           'snap_cx': geo['cx'], 'snap_cy': geo['cy'], 'snap_w': gray.shape[1], 'snap_h': gray.shape[0],
           'rel_brightness': spot.mean() / liver, 'heterogeneity': spot.std() / liver,
           'spread': (np.percentile(spot, 90) - np.percentile(spot, 10)) / liver}
    out.update(first_order(spot, 'in'))
    out.update(first_order(liver_px, 'ring'))
    no_line = gray.copy()
    no_line[line] = np.nan
    out.update(texture(no_line, geo['cx'], geo['cy'], geo['r_line'], np.median(spot)))
    return out


def window_hu(hu, level=WINDOW[0], width=WINDOW[1]):
    """Hounsfield units -> 0-255 grey, as on a printed abdominal-window image."""
    return np.clip((np.asarray(hu, float) - (level - width / 2)) / width * 255, 0, 255)


def ct_features(hu, lesion, mm_per_px, liver=None, other=None, value_prefix=''):
    """The three features (and the radiomics-style bank) on a CT slice in HU with a lesion mask.

    Same definitions for Mayo (after alignment) and MCT-LTDiag:
      grey = abdominal window W400/L40 mapped to 0-255;
      lesion pixels = mask eroded by one pixel (if enough pixels remain);
      liver reference = band from 2 mm to 2 + max(5 mm, 0.8 x lesion radius) outside the mask,
                        restricted to the liver mask when one is available (>= 20 pixels),
                        excluding other lesions and grey values <= 40 or >= 235.
    Also returns the HU contrast (lesion mean HU minus liver median HU).
    """
    gray = window_hu(hu)
    inside = ndimage.binary_erosion(lesion, iterations=1)
    if inside.sum() < 10:
        inside = lesion
    radius_mm = np.sqrt(lesion.sum() / np.pi) * mm_per_px
    dist_mm = ndimage.distance_transform_edt(~lesion) * mm_per_px
    band = (dist_mm >= 2) & (dist_mm <= 2 + max(5, 0.8 * radius_mm)) & (gray > 40) & (gray < 235)
    if other is not None:
        band &= ~other
    ring = band & liver if (liver is not None and (band & liver).sum() >= 20) else band
    if ring.sum() < 20 and liver is None:          # Mayo crops near the edge: allow a wider band
        ring = (dist_mm >= 2) & (dist_mm <= 2 + 2 * max(5, 0.8 * radius_mm)) & (gray > 40) & (gray < 235)
    if ring.sum() < 5 or inside.sum() == 0:
        keys = ['rel_brightness', 'heterogeneity', 'spread', 'lesion_hu', 'liver_hu', 'contrast_hu']
        out = {f'{value_prefix}{k}': np.nan for k in keys}
        out.update({f'{value_prefix}diameter_mm': 2 * radius_mm, f'{value_prefix}ring_px': int(ring.sum()),
                    f'{value_prefix}ring_in_liver': 0})
        return out
    spot, liver_px = gray[inside], gray[ring]
    liver_level = np.median(liver_px)
    hu_in, hu_ring = np.asarray(hu, float)[inside], np.asarray(hu, float)[ring]
    out = {f'{value_prefix}rel_brightness': spot.mean() / liver_level,
           f'{value_prefix}heterogeneity': spot.std() / liver_level,
           f'{value_prefix}spread': (np.percentile(spot, 90) - np.percentile(spot, 10)) / liver_level,
           f'{value_prefix}diameter_mm': 2 * radius_mm,
           f'{value_prefix}lesion_hu': hu_in.mean(), f'{value_prefix}liver_hu': np.median(hu_ring),
           f'{value_prefix}contrast_hu': hu_in.mean() - np.median(hu_ring),
           f'{value_prefix}ring_px': int(ring.sum()), f'{value_prefix}ring_in_liver': int(ring is not band)}
    if not value_prefix:
        out.update(first_order(spot, 'in'))
        out.update(first_order(liver_px, 'ring'))
        ys, xs = np.nonzero(lesion)
        out.update(texture(gray, xs.mean(), ys.mean(), radius_mm / mm_per_px, np.median(spot)))
    return out


def _find(data, pattern):
    import glob
    hits = sorted(glob.glob(str(data) + '/**/' + pattern, recursive=True))
    return hits[0] if hits else None


def load_mayo_hu_index(data):
    """Index of the Mayo HU crops: more_data/mayo_hu.csv, overridden per patient by mayo_hu_fix/ if present."""
    import os
    base_csv = _find(data, 'more_data/mayo_hu.csv')
    idx = pd.read_csv(base_csv)
    idx['path'] = [os.path.join(os.path.dirname(base_csv), 'mayo_hu', f) for f in idx['file']]
    fix_csv = _find(data, 'mayo_hu_fix/mayo_hu.csv')
    if fix_csv:
        fix = pd.read_csv(fix_csv)
        fix['path'] = [os.path.join(os.path.dirname(fix_csv), 'mayo_hu', f) for f in fix['file']]
        base_paths = dict(zip(idx['case'] + '_' + idx['lesion'].astype(str), idx['path']))
        fix['path_base'] = [base_paths.get(k) for k in fix['case'] + '_' + fix['lesion'].astype(str)]
        idx = pd.concat([idx[~idx['case'].isin(fix['case'])], fix], ignore_index=True)
    if 'path_base' not in idx:
        idx['path_base'] = None
    idx['key'] = idx['case'] + '_' + idx['lesion'].astype(str)
    return idx


def load_mct_index(data):
    """MCT-LTDiag tumour table (MCT_extract/), overridden per case by MCT_extract_fix/ if present.

    Cases whose archive (file_plan.csv) does not belong to them are excluded and reported.
    """
    import os
    base_csv = _find(data, 'MCT_extract/tumours.csv')
    t = pd.read_csv(base_csv)
    t['path'] = [os.path.join(os.path.dirname(base_csv), 'tumours', f) for f in t['file']]
    plan = pd.read_csv(os.path.join(os.path.dirname(base_csv), 'file_plan.csv'))
    fix_csv = _find(data, 'MCT_extract_fix/tumours.csv')
    if fix_csv:
        fx = pd.read_csv(fix_csv)
        fx['path'] = [os.path.join(os.path.dirname(fix_csv), 'tumours', f) for f in fx['file']]
        t = pd.concat([t[~t['case'].isin(fx['case'])], fx], ignore_index=True)
        fplan = os.path.join(os.path.dirname(fix_csv), 'file_plan.csv')
        if os.path.exists(fplan):
            fp = pd.read_csv(fplan)
            plan = pd.concat([plan[~plan['case'].isin(fp['case'])], fp[fp['case'].isin(fx['case'])]],
                             ignore_index=True)
    plan['owner'] = plan['file'].str.replace(r'\.(tar\.gz|tgz|tar|zip)$', '', regex=True)
    wrong = sorted(plan.loc[plan['owner'] != plan['case'], 'case'])
    meta_csv = os.path.join(os.path.dirname(base_csv), 'meta_info_patient.csv')
    meta = pd.read_csv(meta_csv) if os.path.exists(meta_csv) else None
    return t, plan, wrong, meta
