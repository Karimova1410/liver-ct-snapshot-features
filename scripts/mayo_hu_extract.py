"""
mayo_hu_extract.py - Mayo lesions in Hounsfield units from the original full-dose CT (run in Google Colab).

Source: Imaging Data Commons, collection 'ldct_and_projection_data', series 'Full Dose Images'
(the same series as the SeriesUID column of Abdomen_v11; one known error in that column: L244 lists the
series of L251 - the series is chosen here by PatientID and the mismatch is recorded).

For every lesion in Abdomen_v11 2026.xlsx it keeps 2*K+1 slices around the slice number in the table
and a (2*CROP) x (2*CROP) pixel crop around the table position, in HU.

Version 2 (fixes): K is now a parameter (default 8 slices each side, version 1 kept only 2) because on
Siemens scans the table slice number can be several slices away from the slice that the radiologist
marked; the crop is larger (160 x 160) because Siemens table positions can be shifted by up to ~20
pixels; the downloaded SeriesInstanceUID and any mismatch with the table are recorded.
The analysis (analysis/align_mayo.py) finds the exact slice and position from the radiologist's snapshot.

Run (all patients, ~6 GB downloaded one series at a time on Colab's disk):
    python mayo_hu_extract.py --mayo "Abdomen_v11 2026.xlsx"
Only the 10 patients whose lesions could not be aligned with 5 slices, into a separate folder
that the analysis merges automatically:
    python mayo_hu_extract.py --mayo "Abdomen_v11 2026.xlsx" --out mayo_hu_fix \
        --cases L006 L049 L071 L125 L134 L148 L150 L178 L203 L277
"""
import argparse
import glob
import shutil
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

CROP = 80   # half-size of the crop in pixels (160 x 160)


def mayo_spots(xlsx):
    raw = pd.read_excel(xlsx, sheet_name='Abdomen', header=1)
    loc = raw['Location_(Pixel Coordinates)'].astype(str)
    xyz = loc.str.extract(r'C\s*([\d.]+)\s+([\d.]+)\s+(\d+)').astype(float)
    return pd.DataFrame({'case': raw['Case'], 'lesion': raw['Lesion ID'].astype(int),
                         'R': loc.str.extract(r'R\s*([\d.]+)')[0].astype(float),
                         'x': xyz[0], 'y': xyz[1], 'slice': xyz[2].astype(int),
                         'series_uid_table': raw['SeriesUID']})


def crop(arr, x, y):
    out = np.full((2 * CROP, 2 * CROP), -1024, dtype=np.int16)
    r0, c0 = int(round(y)) - CROP, int(round(x)) - CROP
    rs, cs = max(r0, 0), max(c0, 0)
    re_, ce = min(r0 + 2 * CROP, arr.shape[0]), min(c0 + 2 * CROP, arr.shape[1])
    out[rs - r0:re_ - r0, cs - c0:ce - c0] = arr[rs:re_, cs:ce]
    return out, (c0, r0)


def process_series(files, spots, out_dir, k, uid):
    import pydicom
    heads = {}
    for f in files:
        h = pydicom.dcmread(f, stop_before_pixels=True)
        heads[int(h.InstanceNumber)] = (f, h)
    insts = sorted(heads)
    first = heads[insts[0]][1]
    rows, cache = [], {}

    def hu(inst):
        if inst not in cache:
            ds = pydicom.dcmread(heads[inst][0])
            cache[inst] = (ds.pixel_array * float(getattr(ds, 'RescaleSlope', 1))
                           + float(getattr(ds, 'RescaleIntercept', 0))).astype(np.int16)
        return cache[inst]

    for s in spots.itertuples():
        stack, used, zpos = [], [], []
        origin = (int(round(s.x)) - CROP, int(round(s.y)) - CROP)
        for d in range(-k, k + 1):
            inst = s.slice + d
            if inst in heads:
                c, origin = crop(hu(inst), s.x, s.y)
                stack.append(c); used.append(inst); zpos.append(float(heads[inst][1].ImagePositionPatient[2]))
            else:
                stack.append(np.full((2 * CROP, 2 * CROP), -1024, np.int16)); used.append(-1); zpos.append(np.nan)
        name = f'{s.case}_{s.lesion}.npz'
        np.savez_compressed(out_dir / name, hu=np.stack(stack), instances=np.array(used), z_mm=np.array(zpos),
                            origin=np.array(origin),
                            spacing=np.array([float(v) for v in first.PixelSpacing] + [float(first.SliceThickness)]))
        rows.append({'case': s.case, 'lesion': s.lesion, 'R': s.R, 'x': s.x, 'y': s.y, 'slice': s.slice, 'file': name,
                     'n_slices': len(insts), 'inst_min': insts[0], 'inst_max': insts[-1],
                     'pixel_mm': float(first.PixelSpacing[0]), 'slice_mm': float(first.SliceThickness),
                     'kernel': str(getattr(first, 'ConvolutionKernel', '')), 'kvp': getattr(first, 'KVP', ''),
                     'manufacturer': str(getattr(first, 'Manufacturer', '')), 'rows': int(first.Rows),
                     'cols': int(first.Columns), 'series_uid': uid,
                     'series_uid_matches_table': int(uid == s.series_uid_table)})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mayo', required=True, help='path to Abdomen_v11 2026.xlsx')
    ap.add_argument('--out', default='more_data')
    ap.add_argument('--slices', type=int, default=8, help='slices kept on each side of the table slice')
    ap.add_argument('--cases', nargs='*', default=[], help='only these patients (default: all 75)')
    ap.add_argument('--limit', type=int, default=0, help='only this many patients (test run)')
    a = ap.parse_args()

    from idc_index import IDCClient
    client = IDCClient()
    idx = client.index
    series = idx[(idx.collection_id == 'ldct_and_projection_data') & (idx.SeriesDescription == 'Full Dose Images')]
    spots = mayo_spots(a.mayo)
    cases = sorted(a.cases or spots.case.unique())[:a.limit or None]
    need = series[series.PatientID.isin(cases)]
    print(f'{len(cases)} patients, {spots.case.isin(cases).sum()} lesions, '
          f'download {need.series_size_MB.sum() / 1024:.1f} GB (one series at a time)')
    out = Path(a.out)
    out_dir = out / 'mayo_hu'
    out_dir.mkdir(parents=True, exist_ok=True)
    table = out / 'mayo_hu.csv'
    done = set(pd.read_csv(table).case) if table.exists() else set()
    for i, case in enumerate(cases, 1):
        if case in done:
            continue
        hits = need[need.PatientID == case]
        if len(hits) != 1:
            print(f'  [{i}/{len(cases)}] {case}: {len(hits)} full-dose series found - SKIPPED')
            continue
        uid = hits.SeriesInstanceUID.iloc[0]
        tmp = out / '_tmp'
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        try:
            client.download_from_selection(downloadDir=str(tmp), seriesInstanceUID=[uid],
                                           dirTemplate='%SeriesInstanceUID', show_progress_bar=False)
            files = glob.glob(str(tmp / '**' / '*.dcm'), recursive=True)
            rows = process_series(files, spots[spots.case == case], out_dir, a.slices, uid)
            pd.DataFrame(rows).to_csv(table, mode='a', header=not table.exists(), index=False)
            bad = sum(1 - r['series_uid_matches_table'] for r in rows)
            print(f'  [{i}/{len(cases)}] {case}: {len(rows)} lesions' + (f' (table SeriesUID differs for {bad})' if bad else ''))
        except Exception as e:
            print(f'  [{i}/{len(cases)}] {case}: SKIPPED ({e})')
            with open(out / 'log.txt', 'a') as f:
                f.write(f'mayo {case}\t{e}\n')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    z = Path(str(out) + '.zip')
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in out.rglob('*'):
            if p.is_file() and '_tmp' not in p.parts:
                zf.write(p, p.relative_to(out.parent))
    print(f'\nDone: {z.resolve()} ({z.stat().st_size / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()
