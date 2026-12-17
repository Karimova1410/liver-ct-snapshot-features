"""
mct_extract.py - take only what our study needs from the MCT-LTDiag dataset.

MCT-LTDiag (Harvard Dataverse, doi:10.7910/DVN/S3RW15, licence CC0) holds 517 liver CT cases.
We need only metastases (BCLM, CRLM) and hemangiomas (HH): 314 cases.

For every case the script:
  1. downloads the case archive (.tar) from Dataverse,
  2. takes out only the portal-venous image and its masks,
  3. for every tumour, cuts out the slice where the tumour is largest (raw HU values + masks),
  4. deletes the archive again.
At the end everything is packed into  MCT_extract.zip  (about 30-60 MB) - that is the file to send back.

Needs: Python 3.9+ and   pip install requests numpy scipy nibabel
Run:   python mct_extract.py --list       (1: shows how many GB will be downloaded)
       python mct_extract.py --limit 3    (2: try 3 cases first)
       python mct_extract.py              (3: all 314 cases)

Version 2 (fixes): archives are matched to cases by exact case ID (v1 matched by substring and gave
four cases another patient's archive); a liver mask whose size differs from the image is skipped
instead of stopping the case; --redo re-extracts chosen cases:
       python mct_extract.py --redo 230218a1 230312a1 230408a1 230525c1 240504e30
or, into a separate folder that the analysis merges automatically:
       python mct_extract.py --out MCT_extract_fix --cases 230218a1 230312a1 230408a1 230525c1 240504e30

The Dataverse API token is asked for when the script starts (or read from the DATAVERSE_TOKEN
environment variable). Keep it to yourself: never paste it into a chat or a shared file.
The script can be stopped and started again: finished cases are skipped.

In Google Colab: upload this file, then run in cells
    !pip -q install nibabel
    import os, getpass; os.environ['DATAVERSE_TOKEN'] = getpass.getpass('token: ')
    !python mct_extract.py --list
    !python mct_extract.py --limit 3
    !python mct_extract.py
and download MCT_extract.zip from the Files panel.
"""
import argparse, csv, getpass, gzip, os, tarfile, time, zipfile
from pathlib import Path

import numpy as np
import requests
import nibabel as nib
from scipy import ndimage

DOI = 'doi:10.7910/DVN/S3RW15'
API = 'https://dataverse.harvard.edu/api'
META_URL = 'https://raw.githubusercontent.com/Hoyant-Su/Multi-phase_LT_Benchmark/main/meta/'
KEEP_TYPES = {'BCLM': 1, 'CRLM': 1, 'HH': 0}       # 1 = metastasis, 0 = hemangioma (harmless)
MAX_TUMOURS_PER_CASE = 10
MIN_TUMOUR_VOXELS = 30


def get_meta(out):
    """Case list with tumour type (from the dataset authors' GitHub)."""
    rows = {}
    for name in ['meta_info_patient.csv', 'meta_info_tumor.csv']:
        path = out / name
        if not path.exists():
            r = requests.get(META_URL + name, timeout=60); r.raise_for_status()
            path.write_bytes(r.content)
    with open(out / 'meta_info_patient.csv', newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            if row['type'] in KEEP_TYPES:
                rows[row['ID']] = row['type']
    return rows


def list_files(token):
    r = requests.get(f'{API}/datasets/:persistentId', params={'persistentId': DOI},
                     headers={'X-Dataverse-key': token}, timeout=120)
    r.raise_for_status()
    files = []
    for f in r.json()['data']['latestVersion']['files']:
        d = f['dataFile']
        files.append({'id': d['id'], 'name': d['filename'], 'size': d.get('filesize', 0),
                      'dir': f.get('directoryLabel', '')})
    return files


def archive_owner(f):
    """Case ID an archive belongs to: its file name without extension, or the folder it sits in."""
    stem = f['name'].split('/')[-1]
    for ext in ('.tar.gz', '.tgz', '.tar', '.zip'):
        if stem.lower().endswith(ext):
            stem = stem[:-len(ext)]
            break
    return stem, (f['dir'] or '').strip('/').split('/')[-1]


def pick_files(files, cases):
    """For every case choose its own archive; prefer NIfTI over raw DICOM.

    FIX (v2): the first version matched by substring ('230218a1' in '230218a10.tar'), so four cases
    (230218a1, 230312a1, 230408a1, 230525c1) were given the archive of another patient.
    Now the archive's own case ID must equal the case ID exactly.
    """
    chosen = {}
    for cid in cases:
        hits = [f for f in files if cid in archive_owner(f)]
        if not hits:
            continue
        no_dicom = [f for f in hits if 'dicom' not in (f['name'] + f['dir']).lower()
                    and 'dcm' not in (f['name'] + f['dir']).lower()]
        pool = no_dicom or hits
        chosen[cid] = min(pool, key=lambda f: f['size'] or 1e18)
    return chosen


def download(file, token, dest):
    part = dest.with_suffix(dest.suffix + '.part')
    for attempt in range(4):
        try:
            with requests.get(f'{API}/access/datafile/{file["id"]}', headers={'X-Dataverse-key': token},
                              stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(part, 'wb') as fd:
                    for chunk in r.iter_content(chunk_size=4 * 1024 * 1024):
                        fd.write(chunk)
            part.replace(dest)
            return
        except Exception as e:
            print(f'    download problem ({e}), retry {attempt + 1}/3')
            time.sleep(10)
    raise RuntimeError('download failed')


def find_members(tar):
    """Portal-venous image, tumour mask and liver mask inside a case archive."""
    names = [m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith(('.nii.gz', '.nii'))]
    low = lambda m: m.name.lower().replace('\\', '/')
    pvp = [m for m in names if 'pvp' in low(m)]
    image = [m for m in pvp if 'mask' not in low(m) and 'label' not in low(m) and 'seg' not in low(m)]
    tumour = [m for m in pvp if 'mask' in low(m) and 'liver' not in low(m)]
    liver = [m for m in pvp if 'liver' in low(m) and ('mask' in low(m) or 'seg' in low(m))]
    pick = lambda lst: min(lst, key=lambda m: len(m.name)) if lst else None
    return pick(image), pick(tumour), pick(liver), [m.name for m in names]


def read_nifti(tar, member):
    data = tar.extractfile(member).read()
    if member.name.lower().endswith('.gz'):
        data = gzip.decompress(data)
    img = nib.Nifti1Image.from_bytes(data)
    return nib.as_closest_canonical(img)          # axis 2 = head-feet, so [:, :, z] is an axial slice


def cut_tumours(cid, ctype, image, tumour_img, liver_img, out_dir):
    hu = np.asarray(image.dataobj, dtype=np.float32)   # HU values (nibabel applies the scaling)
    tmask = np.asarray(tumour_img.dataobj) > 0
    lmask = np.asarray(liver_img.dataobj) > 0 if liver_img is not None else None
    if tmask.shape != hu.shape:
        raise ValueError(f'mask shape {tmask.shape} differs from image {hu.shape}')
    if lmask is not None and lmask.shape != hu.shape:
        # FIX (v2): case 240504e30 has a liver mask with fewer slices than the image. Keep the case and
        # measure the liver ring without the liver mask (the analysis records this as liver_mask = 0).
        print(f'    liver mask shape {lmask.shape} differs from image {hu.shape}: liver mask not used')
        lmask = None
    sx, sy, sz = [float(v) for v in image.header.get_zooms()[:3]]

    comps, n = ndimage.label(tmask)
    sizes = ndimage.sum(tmask, comps, range(1, n + 1))
    order = [i + 1 for i in np.argsort(sizes)[::-1] if sizes[i] >= MIN_TUMOUR_VOXELS][:MAX_TUMOURS_PER_CASE]
    rows = []
    for k, comp in enumerate(order, start=1):
        this = comps == comp
        areas = this.sum(axis=(0, 1))
        z = int(np.argmax(areas))
        sl = this[:, :, z]
        xs, ys = np.nonzero(sl)
        diam_px = max(xs.max() - xs.min(), ys.max() - ys.min()) + 1
        margin = int(max(0.5 * diam_px, 20 / min(sx, sy)))       # half a diameter, at least 2 cm of liver around
        x0, x1 = max(xs.min() - margin, 0), min(xs.max() + margin + 1, hu.shape[0])
        y0, y1 = max(ys.min() - margin, 0), min(ys.max() + margin + 1, hu.shape[1])
        crop_hu = np.clip(hu[x0:x1, y0:y1, z], -1024, 3071).round().astype(np.int16)
        crop_mask = np.where(sl[x0:x1, y0:y1], 1, np.where(tmask[x0:x1, y0:y1, z], 2, 0)).astype(np.uint8)
        crop_liver = (lmask[x0:x1, y0:y1, z].astype(np.uint8) if lmask is not None
                      else np.zeros_like(crop_mask))
        name = f'{cid}_{k}'
        np.savez_compressed(out_dir / f'{name}.npz', hu=crop_hu, tumour=crop_mask, liver=crop_liver,
                            spacing=np.array([sx, sy, sz], dtype=np.float32))
        area_mm2 = float(sl.sum() * sx * sy)
        rows.append({'case': cid, 'type': ctype, 'metastasis': KEEP_TYPES[ctype], 'tumour': k,
                     'n_tumours': len(order), 'voxels': int(sizes[comp - 1]),
                     'volume_mm3': round(float(sizes[comp - 1] * sx * sy * sz), 1),
                     'max_area_mm2': round(area_mm2, 1),
                     'eq_diameter_mm': round(2 * np.sqrt(area_mm2 / np.pi), 1),
                     'slice': z, 'spacing_x': sx, 'spacing_y': sy, 'slice_mm': sz,
                     'liver_mask': int(lmask is not None), 'file': f'{name}.npz'})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='MCT_extract', help='output folder')
    ap.add_argument('--limit', type=int, default=0, help='process only this many cases (test run)')
    ap.add_argument('--list', action='store_true', help='only list the files and sizes')
    ap.add_argument('--cases', nargs='*', default=[],
                    help='only these case IDs (use with a new --out folder, e.g. --out MCT_extract_fix)')
    ap.add_argument('--redo', nargs='*', default=[],
                    help='case IDs to extract again (their old rows and files are removed first), e.g. '
                         '--redo 230218a1 230312a1 230408a1 230525c1 240504e30')
    args = ap.parse_args()

    out = Path(args.out); (out / 'tumours').mkdir(parents=True, exist_ok=True)
    tmp = out / '_download'; tmp.mkdir(exist_ok=True)
    token = os.environ.get('DATAVERSE_TOKEN') or getpass.getpass('Dataverse API token (not shown): ').strip()

    cases = get_meta(out)
    print(f'Cases we need: {len(cases)}  ' + str({t: list(cases.values()).count(t) for t in KEEP_TYPES}))
    files = list_files(token)
    chosen = pick_files(files, cases)
    total = sum(f['size'] for f in chosen.values())
    print(f'Dataverse lists {len(files)} files; matched {len(chosen)} of {len(cases)} cases; '
          f'download about {total / 1e9:.1f} GB in total (one archive at a time, each deleted after use).')
    if not chosen:
        print('No file names matched the case IDs. First 30 names on Dataverse:')
        for f in files[:30]:
            print('   ', f['dir'], f['name'], f['size'])
        print('Send these names (NOT the token) so the script can be adjusted.')
        return
    if args.list:
        with open(out / 'file_plan.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f); w.writerow(['case', 'type', 'file', 'dir', 'size_bytes'])
            for cid, fi in chosen.items():
                w.writerow([cid, cases[cid], fi['name'], fi['dir'], fi['size']])
        print('Plan saved to', out / 'file_plan.csv')
        return

    table = out / 'tumours.csv'
    done = set()
    if table.exists():
        with open(table, newline='', encoding='utf-8') as f:
            done = {r['case'] for r in csv.DictReader(f)}
    log = open(out / 'log.txt', 'a', encoding='utf-8')
    fields = ['case', 'type', 'metastasis', 'tumour', 'n_tumours', 'voxels', 'volume_mm3', 'max_area_mm2',
              'eq_diameter_mm', 'slice', 'spacing_x', 'spacing_y', 'slice_mm', 'liver_mask', 'file']
    if args.redo:
        if table.exists():
            with open(table, newline='', encoding='utf-8') as f:
                kept = [r for r in csv.DictReader(f) if r['case'] not in args.redo]
            with open(table, 'w', newline='', encoding='utf-8') as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(kept)
        for cid in args.redo:
            for p in (out / 'tumours').glob(f'{cid}_*.npz'):
                p.unlink()
        done -= set(args.redo)
        print('Will extract again:', ', '.join(args.redo))
    # keep a record of which archive was used for every case (checked by the analysis)
    with open(out / 'file_plan.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['case', 'type', 'file', 'dir', 'size_bytes'])
        for cid, fi in chosen.items():
            w.writerow([cid, cases[cid], fi['name'], fi['dir'], fi['size']])
    todo = [c for c in chosen if c not in done]
    if args.cases:
        todo = [c for c in todo if c in args.cases]
    if args.redo:
        todo = [c for c in todo if c in args.redo]
    if args.limit:
        todo = todo[:args.limit]
    print(f'Already done: {len(done)}; to do now: {len(todo)}')

    for i, cid in enumerate(todo, start=1):
        fi = chosen[cid]
        print(f'[{i}/{len(todo)}] {cid} ({cases[cid]}), {fi["size"] / 1e6:.0f} MB')
        archive = tmp / fi['name']
        try:
            download(fi, token, archive)
            if tarfile.is_tarfile(archive):
                with tarfile.open(archive, 'r:*') as tar:
                    image_m, tumour_m, liver_m, names = find_members(tar)
                    if image_m is None or tumour_m is None:
                        raise ValueError('portal-venous image or mask not found; files inside: ' + '; '.join(names[:20]))
                    rows = cut_tumours(cid, cases[cid], read_nifti(tar, image_m), read_nifti(tar, tumour_m),
                                       read_nifti(tar, liver_m) if liver_m else None, out / 'tumours')
            else:
                raise ValueError(f'{fi["name"]} is not a .tar archive')
            new = not table.exists()
            with open(table, 'a', newline='', encoding='utf-8') as f:
                w = csv.DictWriter(f, fieldnames=fields)
                if new:
                    w.writeheader()
                w.writerows(rows)
            print(f'    {len(rows)} tumour(s) saved')
        except Exception as e:
            print('    SKIPPED:', e); log.write(f'{cid}\t{e}\n'); log.flush()
        finally:
            for p in tmp.glob('*'):
                p.unlink()

    zpath = Path(str(out) + '.zip')
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file() and '_download' not in p.parts:
                z.write(p, p.relative_to(out.parent))
    print(f'\nDone. Send this one file: {zpath.resolve()}  ({zpath.stat().st_size / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()
