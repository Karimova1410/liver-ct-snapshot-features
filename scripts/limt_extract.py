"""
limt_v2.py - LiMT lesions, read per scan (fixed version).
The mask numbers in LiMT are not the same in every scan, so for each scan:
  liver = the mask number with the most voxels; every other number = a lesion region.
Scans with ONE lesion type in the file name (1 cyst, 2 hemangioma, 3 metastasis) get that type;
scans with several types are saved too, with the mask number, as type 'mixed'.
Output: limt_v2/ (one .npz per lesion, lesions.csv, labels.csv) and limt_v2.zip.
Run:  python limt_v2.py "/content/drive/MyDrive/LiMT"
"""
import glob, os, re, sys, zipfile
from pathlib import Path
import numpy as np, pandas as pd, nibabel as nib
from scipy import ndimage

TYPES = {'1': 'cyst', '2': 'hemangioma', '3': 'metastasis', '4': 'primary liver cancer'}
MAX_LESIONS, MIN_VOXELS = 5, 30


def scans(folder):
    out = []
    for f in sorted(glob.glob(os.path.join(folder, 'ct', 'volume_*.nii*'))):
        m = re.match(r'volume_(\d+)(?:_(\d+))?\.nii', os.path.basename(f))
        if m and m.group(2):
            seg = glob.glob(os.path.join(folder, 'seg', f'segmentation_{m.group(1)}_{m.group(2)}.nii*'))
            if seg:
                out.append((int(m.group(1)), m.group(2), f, seg[0]))
    return out


def main(folder, out=Path('limt_v2')):
    (out / 'npz').mkdir(parents=True, exist_ok=True)
    lesions, labels = [], []
    todo = [s for s in scans(folder) if any(c in s[1] for c in '123')]
    print(len(todo), 'scans with cysts, hemangiomas or metastases')
    for case, codes, ct_path, seg_path in todo:
        try:
            img = nib.as_closest_canonical(nib.load(ct_path))
            seg = np.asarray(nib.as_closest_canonical(nib.load(seg_path)).dataobj).astype(np.int16)
            ct = np.asarray(img.dataobj, dtype=np.float32)
            vals, counts = np.unique(seg[seg > 0], return_counts=True)
            liver_val = int(vals[np.argmax(counts)])
            liver = seg == liver_val
            any_lesion = (seg > 0) & ~liver
            sx, sy, sz = [float(v) for v in img.header.get_zooms()[:3]]
            single = codes if codes in ('1', '2', '3') else None
            for v, c in zip(vals, counts):
                region = seg == v
                labels.append({'case': case, 'codes': codes, 'value': int(v), 'voxels': int(c), 'is_liver': int(v == liver_val),
                               'mean_HU': float(ct[region].mean())})
                if v == liver_val:
                    continue
                comps, n = ndimage.label(region)
                sizes = ndimage.sum(region, comps, range(1, n + 1))
                order = [i + 1 for i in np.argsort(sizes)[::-1] if sizes[i] >= MIN_VOXELS][:MAX_LESIONS]
                for k, comp in enumerate(order, 1):
                    this = comps == comp
                    z = int(np.argmax(this.sum(axis=(0, 1))))
                    sl = this[:, :, z]; xs, ys = np.nonzero(sl)
                    diam = max(np.ptp(xs), np.ptp(ys)) + 1
                    margin = int(max(0.5 * diam, 20 / min(sx, sy)))
                    x0, x1 = max(xs.min() - margin, 0), min(xs.max() + margin + 1, seg.shape[0])
                    y0, y1 = max(ys.min() - margin, 0), min(ys.max() + margin + 1, seg.shape[1])
                    hu = ct[x0:x1, y0:y1, z]
                    tumour = np.where(sl[x0:x1, y0:y1], 1, np.where(any_lesion[x0:x1, y0:y1, z], 2, 0)).astype(np.uint8)
                    typ = TYPES[single] if single else 'mixed'
                    name = f'{case}_v{v}_{k}.npz'
                    np.savez_compressed(out / 'npz' / name, hu=np.clip(hu, -1024, 3071).round().astype(np.int16), tumour=tumour,
                                        liver=liver[x0:x1, y0:y1, z].astype(np.uint8), spacing=np.array([sx, sy, sz], np.float32))
                    area = float(sl.sum() * sx * sy)
                    lesions.append({'case': case, 'codes': codes, 'value': int(v), 'type': typ,
                                    'metastasis': int(single == '3') if single else -1, 'lesion': k,
                                    'eq_diameter_mm': round(2 * np.sqrt(area / np.pi), 1),
                                    'mean_HU': round(float(hu[tumour == 1].mean()), 1), 'file': name})
            print(f'  scan {case} ({codes}): liver = {liver_val}, lesion numbers {[int(v) for v in vals if v != liver_val]}')
        except Exception as e:
            print(f'  scan {case}: SKIPPED ({e})')
    pd.DataFrame(lesions).to_csv(out / 'lesions.csv', index=False)
    pd.DataFrame(labels).to_csv(out / 'labels.csv', index=False)
    z = Path('limt_v2.zip')
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in out.rglob('*'):
            if p.is_file():
                zf.write(p)
    print(f'Done: {z.resolve()} ({z.stat().st_size / 1e6:.1f} MB)')


if __name__ == '__main__':
    main(sys.argv[1])
