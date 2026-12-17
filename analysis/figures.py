"""
figures.py - draws every figure of the paper from the outputs of run_analysis.py.

    python -I analysis/figures.py --data DATA_DIR --results results

Figures are written as PNG (300 dpi, for Word) and PDF (vector, for LaTeX) to results/figures/.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import ndimage  # noqa: E402
from sklearn.metrics import roc_curve  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Snapshots, _find, find_mark, mark_geometry, window_hu, load_mayo_hu_index  # noqa: E402

# colours: validated categorical slots (dataviz reference palette, light mode); text in text inks
BLUE, ORANGE, AQUA, VIOLET = '#257de0', '#f47230', '#00b894', '#6a4ce2'
GREY, TEXT, TEXT2, RULE = '#9a9a9a', '#191919', '#666666', '#d9d9d9'
plt.rcParams.update({
    'font.family': 'DejaVu Sans', 'font.size': 8.5, 'text.color': TEXT, 'axes.labelcolor': TEXT,
    'axes.edgecolor': '#8c8c8c', 'xtick.color': TEXT2, 'ytick.color': TEXT2, 'axes.linewidth': 0.6,
    'xtick.major.width': 0.6, 'ytick.major.width': 0.6, 'axes.spines.top': False, 'axes.spines.right': False,
    'legend.frameon': False, 'savefig.dpi': 300, 'savefig.bbox': 'tight', 'pdf.fonttype': 42,
})


def save(fig, out, name):
    fig.savefig(out / f'{name}.png')
    fig.savefig(out / f'{name}.pdf')
    plt.close(fig)


def fig_measurement(data, res, out):
    """Fig 1: what is measured - Mayo snapshots (A, B) and MCT-LTDiag slices (C, D)."""
    mayo = pd.read_csv(res / 'mayo_features.csv')
    mct = pd.read_csv(res / 'mct_features.csv')
    snaps = Snapshots(_find(data, 'CR_Abdomen*.zip'))
    ge = mayo[(mayo.scanner == 'GE') & (mayo.closed_contour == 1)]

    def typical(frame, col, extra=None):
        f = frame if extra is None else frame[extra]
        target = f[col].median()
        f = f.assign(dev=(f[col] - target).abs()).sort_values('dev').head(8)
        return f.sort_values('snap_r_line', ascending=False).iloc[0] if 'snap_r_line' in f else f.iloc[0]

    met = typical(ge[ge.diagnosis == 'Metastasis'], 'rel_brightness')
    cyst = typical(ge[ge.diagnosis == 'Cyst'], 'rel_brightness')
    fig, axes = plt.subplots(1, 4, figsize=(7.2, 2.2))
    for ax, row, lab in [(axes[0], met, 'A  Mayo, metastasis'), (axes[1], cyst, 'B  Mayo, cyst')]:
        rgb = snaps.rgb(row.key)
        mark = find_mark(rgb, row.scanner)
        geo = mark_geometry(mark)
        width = max(8.0, 0.8 * geo['r_line'])
        h = int(geo['r_out'] + 2 * width + 12)
        ax.imshow(rgb.mean(axis=2), cmap='gray', vmin=0, vmax=255)
        ax.contour(geo['inside'], levels=[0.5], colors=ORANGE, linewidths=1.2)
        for rr in (geo['r_out'], geo['r_out'] + width):
            ax.add_patch(plt.Circle((geo['cx'], geo['cy']), rr, fill=False, color=BLUE, lw=1.0))
        ax.set_xlim(geo['cx'] - h, geo['cx'] + h); ax.set_ylim(geo['cy'] + h, geo['cy'] - h); ax.axis('off')
        ax.set_title(f'{lab}\nbrightness ratio {row.rel_brightness:.2f}', fontsize=8, loc='left')
    sel = mct[(mct.diameter_mm >= 20) & (mct.diameter_mm <= 60)]
    for ax, typ, lab in [(axes[2], 'BCLM', 'C  External, metastasis'), (axes[3], 'HH', 'D  External, hemangioma')]:
        f = sel[sel.type == typ]
        row = f.assign(dev=(f.heterogeneity - f.heterogeneity.median()).abs()).sort_values('dev').iloc[0]
        d = np.load(row.path)
        les = d['tumour'] == 1
        mm = float(d['spacing'][0])
        dist = ndimage.distance_transform_edt(~les) * mm
        r_mm = np.sqrt(les.sum() / np.pi) * mm
        gray = window_hu(d['hu'])
        band = (dist >= 2) & (dist <= 2 + max(5, 0.8 * r_mm)) & (gray > 40) & (gray < 235) & ~(d['tumour'] == 2)
        if d['liver'].any() and (band & (d['liver'] == 1)).sum() >= 20:
            band &= d['liver'] == 1
        rot = lambda im: np.rot90(im)          # canonical (x, y) array -> radiological view, anterior up  # noqa: E731
        ax.imshow(rot(gray), cmap='gray', vmin=0, vmax=255)
        ax.contour(rot(les), levels=[0.5], colors=ORANGE, linewidths=1.2)
        ax.contour(rot(band), levels=[0.5], colors=BLUE, linewidths=0.8)
        ys, xs = np.nonzero(rot(band | les))
        pad = 6
        ax.set_xlim(xs.min() - pad, xs.max() + pad); ax.set_ylim(ys.max() + pad, ys.min() - pad)
        ax.axis('off')
        ax.set_title(f'{lab}\nheterogeneity {row.heterogeneity:.2f}', fontsize=8, loc='left')
    fig.text(0.02, 0.02, 'Orange: lesion outline. Blue: reference ring of surrounding liver.', color=TEXT2, fontsize=7.5)
    save(fig, out, 'fig1_measurement')


def fig_brightness(res, out, num):
    """Fig 2: brightness ratio on the snapshots, by diagnosis and scanner."""
    mayo = pd.read_csv(res / 'mayo_features.csv')
    order = ['Cyst', 'Metastasis', 'Focal fat', 'Hemangioma']
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.4), sharey=True)
    for ax, sc in zip(axes, ['GE', 'Siemens']):
        sub = mayo[mayo.scanner == sc]
        data_ = [sub[sub.diagnosis == d].rel_brightness.values for d in order]
        bp = ax.boxplot(data_, orientation='horizontal', widths=0.55, patch_artist=True,
                        medianprops=dict(color=TEXT, lw=1.2), whiskerprops=dict(color=TEXT2, lw=0.8),
                        capprops=dict(color=TEXT2, lw=0.8),
                        flierprops=dict(marker='o', ms=3, mfc='none', mec=TEXT2, mew=0.6))
        for patch, d in zip(bp['boxes'], order):
            patch.set_facecolor(ORANGE if d == 'Metastasis' else '#e3e3e3')
            patch.set_edgecolor(TEXT2); patch.set_linewidth(0.6)
        ax.set_yticks(range(1, 5), order)
        ax.axvline(1, ls='--', c=GREY, lw=0.8)
        for i, v in enumerate(data_, 1):
            ax.text(1.02, i, f'n = {len(v)}', transform=ax.get_yaxis_transform(), va='center', fontsize=7, color=TEXT2)
        ax.set_title(f'{sc} snapshots', fontsize=8.5)
        ax.set_xlabel('Lesion brightness / surrounding liver')
        ax.set_xlim(0.45, 1.45)
    fig.subplots_adjust(wspace=0.35)
    save(fig, out, 'fig2_brightness')


def fig_roc(res, out, num):
    """Fig 3: ROC curves in Mayo (cross-validated) and in the external hospital."""
    mayo = pd.read_csv(res / 'mayo_features.csv')
    y = mayo.metastasis.values
    c = res / 'cache'
    curves = [('table', 'Table only', GREY), ('radiomics_table', 'Radiomics-style bank (24) + table', AQUA),
              ('ours', 'Ours: table + 3 snapshot features', BLUE)]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.3))
    ax = axes[0]
    for name, lab, col in curves:
        p = np.load(c / f'{name}_RF_10.npy').mean(axis=0)
        fpr, tpr, _ = roc_curve(y, p)
        ax.plot(fpr, tpr, color=col, lw=1.6, label=f'{lab} ({num[f"{name}_RF_auc"]:.2f})')
        if name == 'ours':
            for t in [0.80, 0.90, 0.95]:
                i = np.argmax(tpr >= t)
                ax.plot(fpr[i], tpr[i], 'o', ms=5, color=col, mec='white', mew=1)
    ax.set_title(f'A  Mayo, {num["n_lesions"]} lesions (cross-validated)', fontsize=8.5, loc='left')
    ax2 = axes[1]
    mct = pd.read_csv(res / 'mct_features.csv')
    ym = mct.metastasis.values
    for tag, lab, col in [('a', 'Snapshot model, external data self-standardised', ORANGE),
                          ('b', 'HU model, fixed parameters', VIOLET)]:
        p = np.load(c / f'external_{tag}.npy')
        fpr, tpr, _ = roc_curve(ym, p)
        ax2.plot(fpr, tpr, color=col, lw=1.6, label=f'{lab} ({num[f"ext_{tag}_auc"]:.2f})')
    ax2.set_title(f'B  MCT-LTDiag, {num["mct_n"]} patients (trained on Mayo only)', fontsize=8.5, loc='left')
    for a in axes:
        a.plot([0, 1], [0, 1], ':', color=GREY, lw=0.8)
        a.set_xlabel('False-positive rate (1 - specificity)'); a.set_ylabel('Sensitivity')
        a.set_xlim(-0.01, 1.01); a.set_ylim(-0.01, 1.01); a.set_aspect('equal')
        a.legend(loc='upper left', bbox_to_anchor=(0.0, -0.2), fontsize=7, handlelength=1.6)
    fig.subplots_adjust(wspace=0.3)
    save(fig, out, 'fig3_roc')


def fig_forest(res, out, num):
    """Fig 4: AUC with 95% CI by subgroup."""
    rows = [
        ('Mayo: all lesions', 'ours', 'Mayo all', num['n_lesions']),
        ('Mayo: metastasis vs cyst', 'cyst', None, None),
        ('Mayo: metastasis vs focal fat', 'focal_fat', None, None),
        ('Mayo: metastasis vs hemangioma', 'hemangioma', None, None),
        ('Mayo: metastasis vs non-cyst benign', 'non_cyst', None, None),
        ('Mayo: diameter < 10 mm', 'under_10mm', None, None),
        ('Mayo: diameter >= 10 mm', 'from_10mm', None, None),
    ]
    fig, ax = plt.subplots(figsize=(7.2, 3.9))
    labels, yv = [], []
    k = 0
    for lab, sub, _, _ in rows:
        yk = -k
        if sub == 'ours':
            est, lo, hi = num['ours_RF_auc'], num['ours_RF_auc_lo'], num['ours_RF_auc_hi']
            tab, n = num['table_RF_auc'], num['n_lesions']
            nb = f'{num["n_metastasis"]}/{num["n_benign"]}'
        else:
            est, lo, hi = num[f'sub_{sub}_ours_auc'], num[f'sub_{sub}_ours_lo'], num[f'sub_{sub}_ours_hi']
            tab = num[f'sub_{sub}_table_auc']
            nb = f'{num[f"sub_{sub}_n_mets"]}/{num[f"sub_{sub}_n_benign"]}'
        ax.plot([lo, hi], [yk, yk], color=BLUE, lw=1.6)
        ax.plot(est, yk, 'o', color=BLUE, ms=6, mec='white', mew=1, zorder=3)
        ax.plot(tab, yk, 'o', ms=5, mfc='white', mec=TEXT2, mew=1, zorder=3)
        ax.text(1.02, yk, f'{est:.2f} ({lo:.2f}-{hi:.2f})   {nb}', transform=ax.get_yaxis_transform(),
                va='center', fontsize=7, color=TEXT)
        labels.append(lab); yv.append(yk); k += 1
    k += 0.5
    for tag, col, lab in [('a', ORANGE, 'snapshot model, self-standardised'), ('b', VIOLET, 'HU model, fixed parameters')]:
        for sub, slab, nb in [('', 'all', f'{num["mct_n_mets"]}/{num["mct_n_hem"]}'),
                              ('_mid', '20-60 mm', f'{num["mct_mid_mets"]}/{num["mct_mid_hem"]}')]:
            yk = -k
            est, lo, hi = num[f'ext_{tag}{sub}_auc'], num[f'ext_{tag}{sub}_lo'], num[f'ext_{tag}{sub}_hi']
            ax.plot([lo, hi], [yk, yk], color=col, lw=1.6)
            ax.plot(est, yk, 'o', color=col, ms=6, mec='white', mew=1, zorder=3)
            ax.text(1.02, yk, f'{est:.2f} ({lo:.2f}-{hi:.2f})   {nb}', transform=ax.get_yaxis_transform(),
                    va='center', fontsize=7, color=TEXT)
            labels.append(f'External, {lab}: {slab}'); yv.append(yk); k += 1
    ax.axvline(0.5, ls='--', color=GREY, lw=0.8)
    ax.set_yticks(yv, labels, fontsize=7.5)
    ax.set_xlim(0.45, 1.0)
    ax.set_xlabel('AUC (95% CI)')
    ax.text(1.02, 1.0, 'AUC (95% CI)   metastases/benign', transform=ax.transAxes, fontsize=7, color=TEXT2, va='bottom')
    h = [plt.Line2D([], [], marker='o', ls='', color=BLUE, ms=6, label='Ours, Mayo (cross-validated)'),
         plt.Line2D([], [], marker='o', ls='', mfc='white', mec=TEXT2, ms=5, label='Table-only model, Mayo'),
         plt.Line2D([], [], marker='o', ls='', color=ORANGE, ms=6, label='External: snapshot model, self-standardised'),
         plt.Line2D([], [], marker='o', ls='', color=VIOLET, ms=6, label='External: HU model, fixed parameters')]
    ax.legend(handles=h, loc='upper center', bbox_to_anchor=(0.35, -0.14), ncol=2, fontsize=7)
    save(fig, out, 'fig4_subgroups')


def fig_calibration(res, out, num):
    """Fig 5: calibration and decision curve of our model in Mayo."""
    mayo = pd.read_csv(res / 'mayo_features.csv')
    y = mayo.metastasis.values
    p = np.load(res / 'cache' / 'pooled_ours.npy')
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.0))
    ax = axes[0]
    bins = pd.qcut(p, 10, duplicates='drop')
    g = pd.DataFrame({'p': p, 'y': y, 'b': bins}).groupby('b', observed=True).agg(pm=('p', 'mean'), ym=('y', 'mean'))
    ax.plot([0, 1], [0, 1], ':', color=GREY, lw=0.8)
    ax.plot(g.pm, g.ym, '-o', color=BLUE, lw=1.6, ms=5, mec='white', mew=1)
    ax.set_xlabel('Predicted probability (decile mean)'); ax.set_ylabel('Observed share of metastases')
    ax.set_xlim(0, 1); ax.set_ylim(0, 1.02); ax.set_aspect('equal')
    ax.set_title('A  Calibration (Mayo, cross-validated)', fontsize=8.5, loc='left')
    ax.text(0.03, 0.96, f'intercept {num["calib_intercept"]:.2f}, slope {num["calib_slope"]:.2f}\nBrier {num["brier"]:.3f}',
            transform=ax.transAxes, va='top', fontsize=7, color=TEXT2)
    d = pd.read_csv(res / 'tables' / 'decision_curve.csv')
    ax2 = axes[1]
    ax2.plot(d.threshold, d.model, color=BLUE, lw=1.6, label='Ours')
    ax2.plot(d.threshold, d.table_only, color=GREY, lw=1.6, label='Table only')
    ax2.plot(d.threshold, d.treat_all, color=TEXT2, lw=0.9, ls='--', label='Follow up all lesions')
    ax2.axhline(0, color=TEXT2, lw=0.9, ls=':', label='Follow up none')
    ax2.set_ylim(-0.1, max(d.model.max(), d.treat_all.max()) + 0.05)
    ax2.set_xlabel('Threshold probability'); ax2.set_ylabel('Net benefit')
    ax2.set_title(f'B  Decision curve (prevalence {num["pct_metastasis"]:.0f}%)', fontsize=8.5, loc='left')
    ax2.legend(fontsize=7, loc='lower left')
    fig.subplots_adjust(wspace=0.35)
    save(fig, out, 'fig5_calibration_dca')


def fig_alignment(data, res, out):
    """Fig S1: matching the radiologist's snapshot to the CT slice in HU."""
    import cv2
    from align_mayo import align_one, inpaint_mark
    from common import load_table
    al = pd.read_csv(res / 'mayo_alignment.csv')
    df, _ = load_table(_find(data, 'Abdomen_v11*.xlsx'))
    idx = load_mayo_hu_index(data)
    snaps = Snapshots(_find(data, 'CR_Abdomen*.zip'))
    ok = al[al.aligned == 1].copy()
    ok['shift_px'] = np.hypot(ok.shift_x_px, ok.shift_y_px)
    picks = [ok[(ok.scanner == 'GE') & (ok.diagnosis == 'Cyst')].sort_values('r_snapshot_ct_px').iloc[-1].key,
             ok[(ok.scanner == 'Siemens') & (ok.shift_px > 8) & (ok.diagnosis == 'Cyst')].sort_values('r_snapshot_ct_px').iloc[-1].key,
             al[al.aligned == 0].sort_values('match_score').iloc[len(al[al.aligned == 0]) // 2].key]
    fig, axes = plt.subplots(3, 3, figsize=(6.4, 6.6))
    for i, key in enumerate(picks):
        r = df[df.key == key].iloc[0]
        a = al[al.key == key].iloc[0]
        m = idx[idx.key == key].iloc[0]
        rgb = snaps.rgb(key)
        mark = find_mark(rgb, r.scanner)
        geo = mark_geometry(mark)
        d = np.load(m.path)
        if d['hu'].shape[0] != a.n_slices_extracted and isinstance(m.path_base, str):
            d = np.load(m.path_base)
        hu = d['hu']
        c0, r0 = [int(v) for v in d['origin']]
        mid = hu.shape[0] // 2
        crops = [window_hu(h).astype(np.float32) for h in hu]
        snap = inpaint_mark(rgb, mark)
        (score, j, s, tlx, tly), _ = align_one(snap, crops, d['instances'] >= 0, (geo['cx'], geo['cy']), snap.shape[1] / 512)
        j = mid + int(a.slice_offset)
        half = 40 * s
        ax = axes[i, 0]
        ax.imshow(rgb.astype(np.uint8)); ax.set_xlim(geo['cx'] - half, geo['cx'] + half); ax.set_ylim(geo['cy'] + half, geo['cy'] - half)
        ax.set_title(f'{key} ({r.scanner}, {r.diagnosis.lower()})\nradiologist snapshot', fontsize=7.5, loc='left')
        ax = axes[i, 1]
        tx, ty = r.x - c0, r.y - r0
        ax.imshow(crops[mid], cmap='gray', vmin=0, vmax=255)
        ax.add_patch(plt.Circle((tx, ty), r.R_table_px if np.isfinite(r.R_table_px) else 5, fill=False, color=ORANGE, lw=1.2))
        ax.set_xlim(tx - 40, tx + 40); ax.set_ylim(ty + 40, ty - 40)
        ax.set_title('CT at table slice and position', fontsize=7.5, loc='left')
        ax = axes[i, 2]
        if a.aligned == 1:
            M = np.float32([[1 / s, 0, -tlx / s], [0, 1 / s, -tly / s]])
            les = cv2.warpAffine(geo['inside'].astype(np.float32), M, (hu.shape[2], hu.shape[1])) > 0.5
            u, v = (geo['cx'] - tlx) / s, (geo['cy'] - tly) / s
            ax.imshow(crops[j], cmap='gray', vmin=0, vmax=255)
            ax.contour(les, levels=[0.5], colors=ORANGE, linewidths=1.2)
            ax.set_xlim(u - 40, u + 40); ax.set_ylim(v + 40, v - 40)
            ax.set_title(f'matched: slice {int(a.slice_offset):+d}, shift {a.shift_x_px:+.0f}/{a.shift_y_px:+.0f} px\n'
                         f'score {a.match_score:.2f}', fontsize=7.5, loc='left')
        else:
            ax.text(0.5, 0.5, f'not found within\n+/-{np.load(m.path)["hu"].shape[0] // 2} slices\n(best score {a.match_score:.2f})',
                    ha='center', va='center', fontsize=8, color=TEXT2, transform=ax.transAxes)
        for ax in axes[i]:
            ax.set_xticks([]); ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_visible(False)
    save(fig, out, 'figS1_alignment')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', required=True)
    ap.add_argument('--results', default='results')
    a = ap.parse_args()
    data, res = Path(a.data), Path(a.results)
    out = res / 'figures'
    out.mkdir(parents=True, exist_ok=True)
    num = json.load(open(res / 'numbers.json'))
    fig_measurement(data, res, out)
    fig_brightness(res, out, num)
    fig_roc(res, out, num)
    fig_forest(res, out, num)
    fig_calibration(res, out, num)
    fig_alignment(data, res, out)
    print('figures written to', out)


if __name__ == '__main__':
    main()
