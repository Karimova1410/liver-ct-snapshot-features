"""
run_analysis.py - reproduces every number and table of the paper (figures: analysis/figures.py).

    python -I analysis/run_analysis.py --data DATA_DIR --out results

DATA_DIR (searched recursively):
    Abdomen_v11*.xlsx, CR_Abdomen*.zip                 Mayo table and snapshots (TCIA)
    more_data/mayo_hu.csv + mayo_hu/                   Mayo HU crops (scripts/mayo_hu_extract.py)
    mayo_hu_fix/ (optional)                            re-extracted Mayo patients, replace the above
    MCT_extract/ (tumours.csv, tumours/, file_plan.csv, meta_info_patient.csv)   MCT-LTDiag
    MCT_extract_fix/ (optional)                        re-extracted MCT cases, replace the above
Outputs in results/: numbers.json (every number quoted in the paper), tables/*.csv, cache/ (predictions).

One AUC estimator is used everywhere: the AUC of the out-of-fold probabilities averaged over the
ten cross-validation repeats ("pooled"); 95% CIs and paired differences come from 2000 bootstrap
resamples of patients on these same probabilities. The mean +/- SD of the ten per-repeat AUCs is
reported as a supplement.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (ANSWER_COLUMNS, Snapshots, _find, ct_features, load_mayo_hu_index, load_mct_index,  # noqa: E402
                    load_table, primary_cancer, snapshot_features)

warnings.filterwarnings('ignore')
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import roc_curve  # noqa: E402
from sklearn.model_selection import GroupShuffleSplit, StratifiedGroupKFold, StratifiedKFold  # noqa: E402
from sklearn.pipeline import make_pipeline  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

PICTURE = ['rel_brightness', 'heterogeneity', 'spread']
CT_PICTURE = ['ct_rel_brightness', 'ct_heterogeneity', 'ct_spread']
REAL_PREVALENCE = 0.20     # share of metastases among small liver lesions in cancer patients (Schwartz 1999: ~80% benign)
EQUIV_MARGIN = 0.05        # equivalence margin for the AUC difference (pre-specified in this revision)
NUM = {}


def put(key, value):
    if isinstance(value, (np.floating, float)):
        value = None if not np.isfinite(value) else round(float(value), 4)
    elif isinstance(value, (np.integer,)):
        value = int(value)
    NUM[key] = value


def logistic():
    return make_pipeline(StandardScaler(), LogisticRegression(class_weight='balanced', max_iter=5000))


def forest():
    return RandomForestClassifier(n_estimators=500, min_samples_leaf=3, class_weight='balanced',
                                  random_state=0, n_jobs=2)


MODELS = {'LR': logistic, 'RF': forest}


# ----------------------------------------------------------------------------- statistics helpers
def auc(y, p, w=None):
    """AUC by ranks (handles ties); optional weights via sklearn."""
    y = np.asarray(y)
    if w is not None:
        from sklearn.metrics import roc_auc_score
        return roc_auc_score(y, p, sample_weight=w)
    n1 = y.sum()
    n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return np.nan
    r = stats.rankdata(p)
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


class PatientBootstrap:
    def __init__(self, groups, n=2000, seed=0):
        rng = np.random.default_rng(seed)
        ids = np.unique(groups)
        rows_of = {g: np.where(groups == g)[0] for g in ids}
        self.samples = [np.concatenate([rows_of[g] for g in rng.choice(ids, len(ids))]) for _ in range(n)]

    def ci(self, fn, level=95):
        vals = np.array([fn(rows) for rows in self.samples])
        vals = vals[np.isfinite(vals)]
        lo = (100 - level) / 2
        return np.percentile(vals, lo), np.percentile(vals, 100 - lo)


def sens_spec(y, p, t=0.5):
    pred = p >= t
    return pred[y == 1].mean(), (~pred[y == 0]).mean()


def ppv_npv(sens, spec, prev):
    ppv = sens * prev / (sens * prev + (1 - spec) * (1 - prev))
    npv = spec * (1 - prev) / (spec * (1 - prev) + (1 - sens) * prev)
    return ppv, npv


def calibration(y, p):
    import statsmodels.api as sm
    p = np.clip(p, 1e-4, 1 - 1e-4)
    lp = np.log(p / (1 - p))
    slope = sm.GLM(y, sm.add_constant(lp), family=sm.families.Binomial()).fit().params[1]
    intercept = sm.GLM(y, np.ones((len(y), 1)), family=sm.families.Binomial(), offset=lp).fit().params[0]
    return intercept, slope, np.mean((p - y) ** 2)


# ----------------------------------------------------------------------------- cross-validation engine
class CV:
    def __init__(self, data, y, groups, scanner_ge, cache_dir, repeats=10):
        self.data, self.y, self.groups, self.ge = data, y, groups, scanner_ge
        self.cache, self.repeats = Path(cache_dir), repeats
        self.cache.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def standardise(train, test, cols, ge_train, ge_test):
        train, test = train.copy(), test.copy()
        for col in cols:
            for sc in (0, 1):
                tr = ge_train == sc
                if tr.sum() < 2:
                    continue
                m, s = train.loc[tr, col].mean(), train.loc[tr, col].std()
                train.loc[tr, col] = (train.loc[tr, col] - m) / s
                test.loc[ge_test == sc, col] = (test.loc[ge_test == sc, col] - m) / s
        return train, test

    def predict(self, name, cols, std_cols, model, repeats=None, by_patient=True, extra=None):
        repeats = repeats or self.repeats
        f = self.cache / f'{name}_{model}_{repeats}{"" if by_patient else "_bylesion"}.npy'
        if f.exists():
            return np.load(f)
        data = self.data if extra is None else self.data.join(extra)
        probs = np.zeros((repeats, len(self.y)))
        for seed in range(repeats):
            if by_patient:
                splits = StratifiedGroupKFold(5, shuffle=True, random_state=seed).split(data, self.y, self.groups)
            else:
                splits = StratifiedKFold(5, shuffle=True, random_state=seed).split(data, self.y)
            for tr, te in splits:
                Xtr, Xte = data.iloc[tr][cols], data.iloc[te][cols]
                Xtr, Xte = self.standardise(Xtr, Xte, std_cols, self.ge[tr], self.ge[te])
                m = MODELS[model]().fit(Xtr.values, self.y[tr])
                probs[seed, te] = m.predict_proba(Xte.values)[:, 1]
        np.save(f, probs)
        return probs


def summarise(y, probs):
    pooled = probs.mean(axis=0)
    per = [auc(y, p) for p in probs]
    s, sp = sens_spec(y, pooled)
    return {'auc': auc(y, pooled), 'auc_rep_mean': np.mean(per), 'auc_rep_sd': np.std(per, ddof=1),
            'bal_acc': (s + sp) / 2, 'sens': s, 'spec': sp}, pooled


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', required=True)
    ap.add_argument('--out', default='results')
    ap.add_argument('--repeats', type=int, default=10)
    ap.add_argument('--boot', type=int, default=2000)
    a = ap.parse_args()
    data, out = Path(a.data), Path(a.out)
    (out / 'tables').mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg):
        print(f'[{time.time() - t0:6.0f}s] {msg}', flush=True)

    # ------------------------------------------------------------------ 1. Mayo data
    df, raw = load_table(_find(data, 'Abdomen_v11*.xlsx'))
    snap_cache = out / 'mayo_snapshot_features.csv'
    if snap_cache.exists():
        feats = pd.read_csv(snap_cache)
    else:
        log('measuring snapshots')
        snaps = Snapshots(_find(data, 'CR_Abdomen*.zip'))
        feats = pd.DataFrame([dict(key=r.key, **snapshot_features(snaps.rgb(r.key), r.scanner))
                              for r in df.itertuples()])
        feats.to_csv(snap_cache, index=False)
    align_csv = out / 'mayo_alignment.csv'
    if not align_csv.exists():
        log('aligning Mayo HU crops to the snapshots')
        subprocess.run([sys.executable, '-I', os.path.join(os.path.dirname(__file__), 'align_mayo.py'),
                        '--data', str(data), '--out', str(out)], check=True)
    al = pd.read_csv(align_csv)
    hu_idx = load_mayo_hu_index(data)
    df = df.merge(feats, on='key').merge(hu_idx[['key', 'pixel_mm', 'slice_mm', 'manufacturer']], on='key', how='left')
    df = df.merge(al[['key', 'aligned', 'match_score', 'slice_offset', 'shift_x_px', 'shift_y_px', 'scale',
                      'r_snapshot_ct_px'] + [c for c in al.columns if c.startswith('ct_')]], on='key', how='left')
    df['primary'] = np.where(df.metastasis == 1, df.complete_diagnosis.apply(primary_cancer), '')

    # lesion size: table radius; where missing, the radius of the radiologist's mark on the snapshot
    scale_med = df[df.aligned == 1].groupby('scanner')['scale'].median()
    r_snap = np.where(df.aligned == 1, df.r_snapshot_ct_px, df.snap_r_line / df.scanner.map(scale_med))
    both = df.R_table_px.notna() & (df.aligned == 1)
    put('size_agreement_n', both.sum())
    put('size_agreement_r', np.corrcoef(df.R_table_px[both], r_snap[both])[0, 1])
    put('size_agreement_median_ratio', np.median(r_snap[both] / df.R_table_px[both]))
    df['radius_px'] = df.R_table_px.fillna(pd.Series(r_snap, index=df.index))
    df['radius_from_snapshot'] = df.R_table_px.isna().astype(int)
    df['diameter_mm'] = 2 * df.radius_px * df.pixel_mm
    df['scanner_GE'] = (df.scanner == 'GE').astype(int)
    seg = pd.get_dummies(df.segment, prefix='seg', drop_first=True).astype(int)
    df = df.join(seg)
    TABLE = ['diameter_mm', 'n_lesions', 'age', 'scanner_GE'] + list(seg.columns)
    RAD = [c for c in feats.columns if c.startswith(('in_', 'ring_', 'glcm_'))]
    y, groups, ge = df.metastasis.values, df.patient.values, df.scanner_GE.values
    put('n_table_inputs', len(TABLE)); put('n_radiomics', len(RAD))

    # ------------------------------------------------------------------ 2. Cohort and H1-H4
    log('descriptives')
    put('n_lesions', len(df)); put('n_patients', df.patient.nunique())
    for d, n in df.diagnosis.value_counts().items():
        put(f'n_{d.replace(" ", "_").lower()}', n)
    put('n_benign', (y == 0).sum()); put('pct_metastasis', y.mean() * 100)
    pat = df.groupby('patient').agg(n=('metastasis', 'size'), mets=('metastasis', 'sum'), age=('age', 'first'),
                                    is_ge=('scanner_GE', 'first'), dose=('dose', 'first'))
    pat['has'] = (pat.mets > 0).astype(int)
    put('patients_ge', pat.is_ge.sum()); put('patients_siemens', (1 - pat.is_ge).sum())
    put('lesions_ge', df.scanner_GE.sum()); put('lesions_siemens', (1 - df.scanner_GE).sum())
    put('patients_with_mets', pat.has.sum()); put('patients_without_mets', (1 - pat.has).sum())
    put('patients_mets_and_benign', ((pat.mets > 0) & (pat.mets < pat.n)).sum())
    put('age_median', pat.age.median()); put('age_min', pat.age.min()); put('age_max', pat.age.max())
    put('diameter_median_mm', df.diameter_mm.median())
    put('diameter_q1_mm', df.diameter_mm.quantile(.25)); put('diameter_q3_mm', df.diameter_mm.quantile(.75))
    put('pct_under_10mm', (df.diameter_mm < 10).mean() * 100)
    put('n_radius_from_snapshot', df.radius_from_snapshot.sum())
    for d, v in df.groupby('diagnosis').diameter_mm.median().items():
        put(f'diameter_median_{d.replace(" ", "_").lower()}', v)
    import statsmodels.api as sm
    import statsmodels.formula.api as smf
    gee = lambda f, d: smf.gee(f, groups='patient', data=d, family=sm.families.Binomial(),  # noqa: E731
                               cov_struct=sm.cov_struct.Exchangeable(), missing='drop').fit()
    put('h1_auc_size_vs_all', auc(y, df.diameter_mm))
    pair = df[df.diagnosis.isin(['Metastasis', 'Cyst'])]
    put('h1_auc_size_vs_cyst', auc(pair.metastasis.values, pair.diameter_mm.values))
    for other in ['Hemangioma', 'Focal fat']:
        pr = df[df.diagnosis.isin(['Metastasis', other])]
        put(f'h1_auc_size_vs_{other.replace(" ", "_").lower()}', auc(pr.metastasis.values, pr.diameter_mm.values))
    put('h1_gee_p', gee('metastasis ~ diameter_mm', df).pvalues['diameter_mm'])
    put('h2_lesions_median_with', pat[pat.has == 1].n.median()); put('h2_lesions_median_without', pat[pat.has == 0].n.median())
    put('h2_p', stats.mannwhitneyu(pat[pat.has == 1].n, pat[pat.has == 0].n).pvalue)
    share = df.groupby('segment').metastasis.mean()
    put('h3_share_min', share.min() * 100); put('h3_share_min_segment', share.idxmin())
    put('h3_share_max', share.max() * 100); put('h3_share_max_segment', share.idxmax())
    put('n_segment_missing', df.segment.isna().sum())
    put('h3_chi2_lesion_p', stats.chi2_contingency(pd.crosstab(df.segment, df.metastasis))[1])
    g3 = gee('metastasis ~ C(segment)', df)
    put('h3_gee_p', float(g3.wald_test_terms(scalar=True).table.loc['C(segment)', 'pvalue']))
    put('h4_age_with', pat[pat.has == 1].age.median()); put('h4_age_without', pat[pat.has == 0].age.median())
    put('h4_age_p', stats.mannwhitneyu(pat[pat.has == 1].age, pat[pat.has == 0].age).pvalue)
    put('h4_ge_share_with', pat[pat.has == 1].is_ge.mean() * 100); put('h4_ge_share_without', pat[pat.has == 0].is_ge.mean() * 100)
    put('h4_scanner_p', stats.fisher_exact(pd.crosstab(pat.is_ge, pat.has).values)[1])
    put('h4_dose_with', pat[pat.has == 1].dose.median()); put('h4_dose_without', pat[pat.has == 0].dose.median())
    put('h4_dose_p', stats.mannwhitneyu(pat[pat.has == 1].dose.dropna(), pat[pat.has == 0].dose.dropna()).pvalue)
    prim = df[df.metastasis == 1].groupby('primary').agg(lesions=('key', 'size'), patients=('patient', 'nunique'))
    prim.sort_values('lesions', ascending=False).to_csv(out / 'tables' / 'primary_cancers.csv')
    put('breast_patients', prim.loc['Breast', 'patients']); put('breast_share_mets', prim.loc['Breast', 'lesions'] / y.sum() * 100)
    put('n_open_contours', (df.closed_contour == 0).sum())
    sub_ct = pd.crosstab(df.diagnosis, df.scanner)
    sub_ct.to_csv(out / 'tables' / 'diagnosis_by_scanner.csv')
    put('focal_fat_siemens', sub_ct.loc['Focal fat', 'Siemens']); put('hemangioma_siemens', sub_ct.loc['Hemangioma', 'Siemens'])
    for sc in ['GE', 'Siemens']:
        for d in ['Cyst', 'Metastasis', 'Focal fat', 'Hemangioma']:
            v = df[(df.scanner == sc) & (df.diagnosis == d)].rel_brightness.median()
            put(f'brightness_{sc}_{d.replace(" ", "_").lower()}', v)
    put('brightness_mets', df[y == 1].rel_brightness.median()); put('brightness_benign', df[y == 0].rel_brightness.median())
    put('brightness_p', stats.mannwhitneyu(df[y == 1].rel_brightness, df[y == 0].rel_brightness).pvalue)
    rho = df[PICTURE].corr(method='spearman')
    put('rho_heterogeneity_spread', rho.loc['heterogeneity', 'spread'])
    put('rho_brightness_heterogeneity', rho.loc['rel_brightness', 'heterogeneity'])
    for sc in ['GE', 'Siemens']:
        put(f'rho_heterogeneity_spread_{sc}', df[df.scanner == sc][['heterogeneity', 'spread']].corr('spearman').iloc[0, 1])

    # alignment summary
    put('aligned_n', (df.aligned == 1).sum()); put('unaligned_n', (df.aligned == 0).sum())
    put('unaligned_patients', df[df.aligned == 0].patient.nunique())
    put('unaligned_siemens', ((df.aligned == 0) & (df.scanner == 'Siemens')).sum())
    put('match_score_median', df.match_score[df.aligned == 1].median())
    shift = df[df.aligned == 1].groupby(['patient', 'scanner'])[['shift_x_px', 'shift_y_px']].median()
    shifted = (np.hypot(shift.shift_x_px, shift.shift_y_px) > 3).groupby(level=1).sum()
    put('patients_shift_gt3_siemens', shifted.get('Siemens', 0)); put('patients_shift_gt3_ge', shifted.get('GE', 0))
    put('aligned_patients_siemens', (shift.index.get_level_values(1) == 'Siemens').sum())
    put('aligned_patients_ge', (shift.index.get_level_values(1) == 'GE').sum())
    put('max_patient_shift_px', np.hypot(shift.shift_x_px, shift.shift_y_px).max())
    ok = df[df.aligned == 1]
    put('slice_offset_nonzero_siemens', (ok[ok.scanner == 'Siemens'].slice_offset != 0).sum())
    put('slice_offset_nonzero_ge', (ok[ok.scanner == 'GE'].slice_offset != 0).sum())
    put('aligned_siemens', (ok.scanner == 'Siemens').sum()); put('aligned_ge', (ok.scanner == 'GE').sum())
    big_cyst = ok[(ok.diagnosis == 'Cyst') & (ok.diameter_mm >= 15)]
    put('cyst_ge15mm_n', len(big_cyst)); put('cyst_ge15mm_hu', big_cyst.ct_lesion_hu.median())
    small_cyst = ok[(ok.diagnosis == 'Cyst') & (ok.diameter_mm < 8)]
    put('cyst_lt8mm_n', len(small_cyst)); put('cyst_lt8mm_hu', small_cyst.ct_lesion_hu.median())
    put('slice_thickness_mm', df.slice_mm.median())
    put('rho_snapshot_ct_brightness', stats.spearmanr(ok.rel_brightness, ok.ct_rel_brightness, nan_policy='omit')[0])
    for sc in ['GE', 'Siemens']:
        o = ok[ok.scanner == sc]
        put(f'rho_snapshot_ct_brightness_{sc}', stats.spearmanr(o.rel_brightness, o.ct_rel_brightness, nan_policy='omit')[0])
    hu_tab = ok.groupby('diagnosis')[['ct_lesion_hu', 'ct_liver_hu', 'ct_contrast_hu']].median()
    hu_tab.to_csv(out / 'tables' / 'mayo_hu_by_diagnosis.csv')
    put('table_series_uid_errors', int((raw.groupby('Case').SeriesUID.first().duplicated(keep=False)).sum()))

    # ------------------------------------------------------------------ 3. Models in Mayo
    log('cross-validation of the feature sets')
    cv = CV(df, y, groups, ge, out / 'cache', a.repeats)
    sets = {
        'size': (['diameter_mm'], []),
        'n_lesions': (['n_lesions'], []),
        'table': (TABLE, []),
        'image': (PICTURE + ['scanner_GE'], PICTURE),
        'ours': (TABLE + PICTURE, PICTURE),
        'radiomics': (RAD + ['scanner_GE'], RAD),
        'radiomics_table': (TABLE + RAD, RAD),
    }
    boot = PatientBootstrap(groups, a.boot)
    rows, pooled = [], {}
    for name, (cols, std) in sets.items():
        for model in ['LR', 'RF']:
            s, p = summarise(y, cv.predict(name, cols, std, model))
            pooled[(name, model)] = p
            lo, hi = boot.ci(lambda r: auc(y[r], p[r]))
            rows.append(dict(features=name, model=model, auc_lo=lo, auc_hi=hi, **s))
            for k, v in s.items():
                put(f'{name}_{model}_{k}', v)
            put(f'{name}_{model}_auc_lo', lo); put(f'{name}_{model}_auc_hi', hi)
        log(f'  {name} done')
    pd.DataFrame(rows).to_csv(out / 'tables' / 'models_mayo.csv', index=False)
    ours, table_only = pooled[('ours', 'RF')], pooled[('table', 'RF')]
    np.save(out / 'cache' / 'pooled_ours.npy', ours)
    for other in ['table', 'image', 'radiomics', 'radiomics_table']:
        q = pooled[(other, 'RF')]
        put(f'diff_ours_{other}', auc(y, ours) - auc(y, q))
        lo, hi = boot.ci(lambda r: auc(y[r], ours[r]) - auc(y[r], q[r]))
        put(f'diff_ours_{other}_lo', lo); put(f'diff_ours_{other}_hi', hi)
        lo90, hi90 = boot.ci(lambda r: auc(y[r], ours[r]) - auc(y[r], q[r]), level=90)
        put(f'diff_ours_{other}_lo90', lo90); put(f'diff_ours_{other}_hi90', hi90)
    put('equiv_margin', EQUIV_MARGIN)
    put('equiv_radiomics_table', int(NUM['diff_ours_radiomics_table_lo90'] > -EQUIV_MARGIN
                                     and NUM['diff_ours_radiomics_table_hi90'] < EQUIV_MARGIN))
    put('equiv_radiomics', int(NUM['diff_ours_radiomics_lo90'] > -EQUIV_MARGIN and NUM['diff_ours_radiomics_hi90'] < EQUIV_MARGIN))

    # ------------------------------------------------------------------ 4. Operating points
    log('operating points, calibration, subgroups')
    pred = ours >= 0.5
    put('tp', pred[y == 1].sum()); put('fn', (~pred[y == 1]).sum()); put('tn', (~pred[y == 0]).sum()); put('fp', pred[y == 0].sum())
    for nm, fn in [('sens', lambda r: sens_spec(y[r], ours[r])[0]), ('spec', lambda r: sens_spec(y[r], ours[r])[1])]:
        lo, hi = boot.ci(fn)
        put(f'ours_{nm}_lo', lo); put(f'ours_{nm}_hi', hi)
    thr_rows = []
    for name, p in [('ours', ours), ('table', table_only)]:
        fpr, tpr, thr = roc_curve(y, p)
        for target in [0.80, 0.90, 0.95]:
            i = np.argmax(tpr >= target)
            fa = fpr[i]
            ppv, npv = ppv_npv(tpr[i], 1 - fa, REAL_PREVALENCE)
            thr_rows.append({'model': name, 'target_sens': target, 'sens': tpr[i], 'false_alarm': fa,
                             'false_alarms_n': int(round(fa * (y == 0).sum())), 'threshold': thr[i],
                             'ppv_at_20pct': ppv, 'npv_at_20pct': npv})
            k = f'{name}_at{int(target * 100)}'
            put(f'{k}_false_alarm', fa * 100); put(f'{k}_false_alarm_n', int(round(fa * (y == 0).sum())))
            put(f'{k}_threshold', thr[i]); put(f'{k}_ppv20', ppv * 100); put(f'{k}_npv20', npv * 100)
    pd.DataFrame(thr_rows).to_csv(out / 'tables' / 'operating_points.csv', index=False)
    s5, sp5 = sens_spec(y, ours)
    for prev, tag in [(REAL_PREVALENCE, '20'), (y.mean(), 'sample')]:
        ppv, npv = ppv_npv(s5, sp5, prev)
        put(f'ours_at05_ppv{tag}', ppv * 100); put(f'ours_at05_npv{tag}', npv * 100)
    put('real_prevalence', REAL_PREVALENCE * 100)
    ci_, cs_, brier = calibration(y, ours)
    put('calib_intercept', ci_); put('calib_slope', cs_); put('brier', brier)

    # decision curve (sample prevalence)
    dca = []
    for pt in np.arange(0.05, 0.81, 0.01):
        tp = ((ours >= pt) & (y == 1)).mean()
        fp = ((ours >= pt) & (y == 0)).mean()
        dca.append({'threshold': pt, 'model': tp - fp * pt / (1 - pt),
                    'treat_all': y.mean() - (1 - y.mean()) * pt / (1 - pt), 'table_only':
                    ((table_only >= pt) & (y == 1)).mean() - ((table_only >= pt) & (y == 0)).mean() * pt / (1 - pt)})
    dca = pd.DataFrame(dca)
    dca.to_csv(out / 'tables' / 'decision_curve.csv', index=False)
    better = dca[(dca.model > dca.treat_all) & (dca.model > 0)]
    put('dca_benefit_from', better.threshold.min()); put('dca_benefit_to', better.threshold.max())

    # subgroups
    sub_rows = []
    benign = df.diagnosis.values
    dmm = df.diameter_mm.values
    med = np.median(dmm)
    put('diameter_split_mm', med)
    subsets = {
        'cyst': (y == 1) | (benign == 'Cyst'),
        'focal_fat': (y == 1) | (benign == 'Focal fat'),
        'hemangioma': (y == 1) | (benign == 'Hemangioma'),
        'non_cyst': (y == 1) | ((y == 0) & (benign != 'Cyst')),
        'smaller_half': dmm <= med, 'larger_half': dmm > med,
        'under_10mm': dmm < 10, 'from_10mm': dmm >= 10,
        'ge': ge == 1, 'siemens': ge == 0,
    }
    for name, m in subsets.items():
        idx = np.where(m)[0]
        yy = y[idx]
        row = {'subgroup': name, 'n': len(idx), 'n_mets': int(yy.sum()), 'n_benign': int((1 - yy).sum())}
        for mname, p in [('ours', ours), ('table', table_only)]:
            pp = p[idx]
            row[f'{mname}_auc'] = auc(yy, pp)
            mask = np.zeros(len(y), bool)
            mask[idx] = True
            lo, hi = boot.ci(lambda r: auc(y[r][mask[r]], p[r][mask[r]]))
            row[f'{mname}_lo'], row[f'{mname}_hi'] = lo, hi
        sub_rows.append(row)
        for k, v in row.items():
            if k != 'subgroup':
                put(f'sub_{name}_{k}', v)
    pd.DataFrame(sub_rows).to_csv(out / 'tables' / 'subgroups_mayo.csv', index=False)
    for d in ['Cyst', 'Focal fat', 'Hemangioma', 'Ablation defect']:
        m = benign == d
        put(f'errors_{d.replace(" ", "_").lower()}', pred[m].sum()); put(f'count_{d.replace(" ", "_").lower()}', m.sum())
    put('missed_mets_diameter', np.median(dmm[(y == 1) & ~pred])); put('caught_mets_diameter', np.median(dmm[(y == 1) & pred]))
    put('missed_mets_under10', ((y == 1) & ~pred & (dmm < 10)).sum())

    # ------------------------------------------------------------------ 5. Robustness
    log('ablations, random splits, pitfalls')
    drop = {'size': ['diameter_mm'], 'n_lesions': ['n_lesions'], 'segment': list(seg.columns), 'age': ['age'],
            'scanner': ['scanner_GE'], 'brightness': ['rel_brightness'], 'heterogeneity_spread': ['heterogeneity', 'spread'],
            'spread': ['spread']}
    for name, cols in drop.items():
        rest = [c for c in TABLE + PICTURE if c not in cols]
        p = cv.predict(f'ablate_{name}', rest, [c for c in PICTURE if c in rest], 'RF', repeats=5).mean(axis=0)
        put(f'ablate_{name}_auc', auc(y, p))
    f = out / 'cache' / 'random_splits.npy'
    if f.exists():
        split_aucs = np.load(f)
    else:
        split_aucs = []
        for tr, te in GroupShuffleSplit(100, test_size=0.3, random_state=0).split(df, y, groups):
            Xtr, Xte = CV.standardise(df.iloc[tr][TABLE + PICTURE], df.iloc[te][TABLE + PICTURE], PICTURE, ge[tr], ge[te])
            split_aucs.append(auc(y[te], forest().fit(Xtr.values, y[tr]).predict_proba(Xte.values)[:, 1]))
        split_aucs = np.array(split_aucs)
        np.save(f, split_aucs)
    put('split_auc_min', split_aucs.min()); put('split_auc_max', split_aucs.max())
    put('split_auc_p5', np.percentile(split_aucs, 5)); put('split_auc_p95', np.percentile(split_aucs, 95))
    p = cv.predict('ours', TABLE + PICTURE, PICTURE, 'RF', repeats=5, by_patient=False).mean(axis=0)
    put('pitfall_lesion_split_auc', auc(y, p))
    cheat = pd.get_dummies(raw[ANSWER_COLUMNS].fillna(-1).astype(str)).astype(int)
    cheat.columns = [f'ans_{i}' for i in range(cheat.shape[1])]
    cheat.index = df.index
    p = cv.predict('leak', TABLE + PICTURE + list(cheat.columns), PICTURE, 'RF', repeats=3, extra=cheat).mean(axis=0)
    put('pitfall_leakage_auc', auc(y, p))

    log('sensitivity analyses')
    w = 1 / df.groupby('patient').patient.transform('size').values
    put('ours_auc_patient_weighted', auc(y, ours, w))
    put('table_auc_patient_weighted', auc(y, table_only, w))
    closed = df.closed_contour.values == 1
    put('ours_auc_closed_only', auc(y[closed], ours[closed]))
    # without the six breast-cancer patients (all their lesions)
    breast_pat = df[df.primary == 'Breast'].patient.unique()
    keep = ~df.patient.isin(breast_pat).values
    cv_nb = CV(df[keep].reset_index(drop=True), y[keep], groups[keep], ge[keep], out / 'cache' / 'no_breast', a.repeats)
    for name in ['ours', 'table']:
        cols, std = sets[name]
        s, _ = summarise(y[keep], cv_nb.predict(name, cols, std, 'RF'))
        put(f'nobreast_{name}_auc', s['auc'])
    put('nobreast_lesions', keep.sum()); put('nobreast_patients', df[keep].patient.nunique())

    # leave one scanner out
    def cross_scanner(cols, std_cols, train_ge, transductive):
        tr, te = np.where(ge == train_ge)[0], np.where(ge != train_ge)[0]
        Xtr, Xte = df.iloc[tr][cols].copy(), df.iloc[te][cols].copy()
        for c in std_cols:                      # each scanner standardised on its own rows (no labels used)
            Xtr[c] = (Xtr[c] - Xtr[c].mean()) / Xtr[c].std()
            if transductive:
                Xte[c] = (Xte[c] - Xte[c].mean()) / Xte[c].std()
        m = forest().fit(Xtr.values, y[tr])
        return auc(y[te], m.predict_proba(Xte.values)[:, 1])
    tcols = [c for c in TABLE if c != 'scanner_GE']
    for train_ge, tag in [(1, 'ge_to_siemens'), (0, 'siemens_to_ge')]:
        put(f'loso_{tag}_ours', cross_scanner(tcols + PICTURE, PICTURE, train_ge, True))
        put(f'loso_{tag}_table', cross_scanner(tcols, [], train_ge, False))

    # ------------------------------------------------------------------ 6. HU analyses on aligned lesions
    log('HU analyses on aligned lesions')
    keep = (df.aligned == 1).values & df[CT_PICTURE].notna().all(axis=1).values
    dh = df[keep].reset_index(drop=True)
    yh, gh, geh = dh.metastasis.values, dh.patient.values, dh.scanner_GE.values
    cvh = CV(dh, yh, gh, geh, out / 'cache' / 'hu', a.repeats)
    bh = PatientBootstrap(gh, a.boot)
    hu_sets = {'ours_snapshot': (TABLE + PICTURE, PICTURE), 'ours_ct': (TABLE + CT_PICTURE, []),
               'image_snapshot': (PICTURE + ['scanner_GE'], PICTURE), 'image_ct': (CT_PICTURE, []),
               'table': (TABLE, [])}
    hp = {}
    for name, (cols, std) in hu_sets.items():
        s, p = summarise(yh, cvh.predict(name, cols, std, 'RF'))
        hp[name] = p
        lo, hi = bh.ci(lambda r: auc(yh[r], p[r]))
        put(f'hu_{name}_auc', s['auc']); put(f'hu_{name}_lo', lo); put(f'hu_{name}_hi', hi)
    put('hu_n_lesions', len(dh)); put('hu_n_patients', dh.patient.nunique())
    put('hu_n_mets', yh.sum()); put('hu_n_benign', (1 - yh).sum())
    d = auc(yh, hp['ours_ct']) - auc(yh, hp['ours_snapshot'])
    lo, hi = bh.ci(lambda r: auc(yh[r], hp['ours_ct'][r]) - auc(yh[r], hp['ours_snapshot'][r]))
    put('hu_diff_ct_minus_snapshot', d); put('hu_diff_lo', lo); put('hu_diff_hi', hi)
    np.save(out / 'cache' / 'hu_keep.npy', keep)
    # leave one scanner out with HU features and no standardisation at all
    for train_ge, tag in [(1, 'ge_to_siemens'), (0, 'siemens_to_ge')]:
        tr, te = np.where(geh == train_ge)[0], np.where(geh != train_ge)[0]
        tc = [c for c in TABLE if c != 'scanner_GE']
        m = forest().fit(dh.iloc[tr][tc + CT_PICTURE].values, yh[tr])
        put(f'loso_{tag}_ours_ct', auc(yh[te], m.predict_proba(dh.iloc[te][tc + CT_PICTURE].values)[:, 1]))

    # ------------------------------------------------------------------ 7. External test: MCT-LTDiag
    log('external test')
    mct_all, plan, wrong, meta = load_mct_index(data)
    put('mct_cases_selected', len(set(plan.case) | set(mct_all.case))); put('mct_wrong_archive', len(wrong))
    NUM['mct_wrong_archive_cases'] = wrong
    missing = sorted(set(plan.case) - set(mct_all.case))
    NUM['mct_missing_cases'] = missing
    put('mct_missing', len(missing))
    mct = mct_all[(mct_all.tumour == 1) & ~mct_all.case.isin(wrong)].reset_index(drop=True)
    rows = []
    for r in mct.itertuples():
        dd = np.load(r.path)
        liver = dd['liver'] == 1 if (int(r.liver_mask) == 1 and dd['liver'].any()) else None
        f1 = ct_features(dd['hu'].astype(float), dd['tumour'] == 1, float(dd['spacing'][0]), liver=liver,
                         other=dd['tumour'] == 2)
        f2 = ct_features(dd['hu'].astype(float), dd['tumour'] == 1, float(dd['spacing'][0]), liver=liver,
                         other=dd['tumour'] == 2, value_prefix='ct_')
        f1.update({k: v for k, v in f2.items() if k in CT_PICTURE})
        rows.append(f1)
    mct = mct.join(pd.DataFrame(rows))
    if meta is not None:
        mct = mct.merge(meta[['ID', 'patient_age', 'patient_sex']].rename(columns={'ID': 'case'}), on='case', how='left')
    mct.to_csv(out / 'mct_features.csv', index=False)
    ym = mct.metastasis.values
    put('mct_n', len(mct)); put('mct_n_mets', ym.sum()); put('mct_n_hem', (1 - ym).sum())
    for t_, n in mct.type.value_counts().items():
        put(f'mct_n_{t_}', n)
    for t_, g in mct.groupby('type'):
        put(f'mct_diameter_{t_}', g.diameter_mm.median()); put(f'mct_brightness_{t_}', g.rel_brightness.median())
        put(f'mct_heterogeneity_{t_}', g.heterogeneity.median())
        if 'patient_age' in g:
            put(f'mct_age_{t_}', pd.to_numeric(g.patient_age.astype(str).str.extract(r'(\d+)')[0], errors='coerce').median())
    put('mct_brightness_mets', mct[ym == 1].rel_brightness.median()); put('mct_brightness_hem', mct[ym == 0].rel_brightness.median())
    put('mct_heterogeneity_mets', mct[ym == 1].heterogeneity.median()); put('mct_heterogeneity_hem', mct[ym == 0].heterogeneity.median())
    put('mct_no_liver_mask', (mct.liver_mask == 0).sum())
    mid = ((mct.diameter_mm >= 20) & (mct.diameter_mm <= 60)).values
    put('mct_mid_n', mid.sum()); put('mct_mid_mets', ym[mid].sum()); put('mct_mid_hem', (1 - ym[mid]).sum())

    def ext_report(tag, p):
        put(f'ext_{tag}_auc', auc(ym, p))
        rng = np.random.default_rng(0)
        bs = [rng.integers(0, len(ym), len(ym)) for _ in range(a.boot)]
        v = [auc(ym[i], p[i]) for i in bs]
        put(f'ext_{tag}_lo', np.nanpercentile(v, 2.5)); put(f'ext_{tag}_hi', np.nanpercentile(v, 97.5))
        put(f'ext_{tag}_mid_auc', auc(ym[mid], p[mid]))
        im = np.where(mid)[0]
        v = [auc(ym[im][i], p[im][i]) for i in [rng.integers(0, len(im), len(im)) for _ in range(a.boot)]]
        put(f'ext_{tag}_mid_lo', np.nanpercentile(v, 2.5)); put(f'ext_{tag}_mid_hi', np.nanpercentile(v, 97.5))
        s, sp = sens_spec(ym, p)
        put(f'ext_{tag}_sens', s * 100); put(f'ext_{tag}_spec', sp * 100)
        put(f'ext_{tag}_tp', (p[ym == 1] >= 0.5).sum()); put(f'ext_{tag}_tn', (p[ym == 0] < 0.5).sum())
        ci_, cs_, br = calibration(ym, p)
        put(f'ext_{tag}_calib_intercept', ci_); put(f'ext_{tag}_calib_slope', cs_); put(f'ext_{tag}_brier', br)
        np.save(out / 'cache' / f'external_{tag}.npy', p)

    # Model A (version 1 of the paper): snapshot-feature model, each dataset standardised on itself
    def zs(frame, cols, grp):
        o = frame[cols].copy()
        for g_ in np.unique(grp):
            m = grp == g_
            o.loc[m] = (o.loc[m] - o.loc[m].mean()) / o.loc[m].std()
        return o
    model_a = forest().fit(zs(df, PICTURE, ge).values, y)
    xm = mct[PICTURE].copy()
    ext_report('a', model_a.predict_proba(zs(mct, PICTURE, np.zeros(len(mct))).values)[:, 1])
    # Model B: the same three features measured in HU (abdominal window) on aligned Mayo lesions,
    # fixed parameters - nothing is estimated from the external data
    model_b = forest().fit(dh[CT_PICTURE].values, yh)
    ext_report('b', model_b.predict_proba(mct[CT_PICTURE].values)[:, 1])
    pb = np.load(out / 'cache' / 'external_b.npy')
    # Mayo values of the same two image-only models, for the honest comparison
    put('ext_a_mayo_cv_auc', NUM['image_RF_auc']); put('ext_b_mayo_cv_auc', NUM['hu_image_ct_auc'])
    # Mayo: the HU model against hemangiomas only
    hm = (yh == 1) | (dh.diagnosis.values == 'Hemangioma')
    put('hu_image_ct_vs_hemangioma_auc', auc(yh[hm], hp['image_ct'][hm]))
    put('image_vs_hemangioma_auc', auc(y[subsets['hemangioma']], pooled[('image', 'RF')][subsets['hemangioma']]))
    put('mayo_hem_brightness_ct', dh[dh.diagnosis == 'Hemangioma'].ct_rel_brightness.median())
    put('mayo_mets_brightness_ct', dh[dh.diagnosis == 'Metastasis'].ct_rel_brightness.median())

    # how the class mix of the external sample changes the results of each approach
    mix = []
    rng = np.random.default_rng(1)
    im, ih = np.where(ym == 1)[0], np.where(ym == 0)[0]
    for prev in [0.2, 0.5, 0.8]:
        res = {'a_sens': [], 'a_spec': [], 'b_sens': [], 'b_spec': []}
        for _ in range(300):
            nm = int(round(200 * prev))
            idx = np.concatenate([rng.choice(im, nm), rng.choice(ih, 200 - nm)])
            sub = mct.iloc[idx]
            pa = model_a.predict_proba(zs(sub, PICTURE, np.zeros(len(sub))).values)[:, 1]
            s, sp = sens_spec(ym[idx], pa)
            res['a_sens'].append(s); res['a_spec'].append(sp)
            s, sp = sens_spec(ym[idx], pb[idx])
            res['b_sens'].append(s); res['b_spec'].append(sp)
        row = {'prevalence': prev, **{k: np.mean(v) * 100 for k, v in res.items()}}
        mix.append(row)
        for k, v in row.items():
            if k != 'prevalence':
                put(f'mix{int(prev * 100)}_{k}', v)
    pd.DataFrame(mix).to_csv(out / 'tables' / 'external_class_mix.csv', index=False)

    # inside MCT-LTDiag: three features against the 24-feature bank, and size alone
    RAD_CT = [c for c in mct.columns if c.startswith(('in_', 'ring_', 'glcm_'))]
    def cv_mct(cols, frame, tag):
        f_ = out / 'cache' / f'mct_{tag}.npy'
        if f_.exists():
            return np.load(f_)
        yy = frame.metastasis.values
        aucs = []
        for seed in range(a.repeats):
            p = np.zeros(len(yy))
            for tr, te in StratifiedKFold(5, shuffle=True, random_state=seed).split(frame, yy):
                p[te] = forest().fit(frame.iloc[tr][cols].values, yy[tr]).predict_proba(frame.iloc[te][cols].values)[:, 1]
            aucs.append(auc(yy, p))
        np.save(f_, np.array(aucs))
        return np.array(aucs)
    midf = mct[mid].reset_index(drop=True)
    for tag, cols in [('size', ['diameter_mm']), ('three', CT_PICTURE), ('bank', RAD_CT)]:
        put(f'mct_cv_{tag}_all', cv_mct(cols, mct, f'{tag}_all').mean())
        put(f'mct_cv_{tag}_mid', cv_mct(cols, midf, f'{tag}_mid').mean())

    # ------------------------------------------------------------------ save
    df.to_csv(out / 'mayo_features.csv', index=False)
    with open(out / 'numbers.json', 'w') as fh:
        json.dump(NUM, fh, indent=1, sort_keys=True)
    log(f'done: {len(NUM)} numbers in {out / "numbers.json"}')


if __name__ == '__main__':
    main()
