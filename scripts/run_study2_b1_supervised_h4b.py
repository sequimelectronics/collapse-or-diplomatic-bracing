"""Study 2 v2.2 Frozen Pre-Registered H4b: Supervised b1 Top-100 Probe P_b1(resolved).

Implements the exact frozen Spec v2.1/v2.2 §2.3 & §3.2 H4b recipe:
- Exact Paper 1 tell_logp_probe.py recipe: vocab >= 5, absent token assigned that
  item's 100th-rank log-prob, standardized (mu, sd + 1e-6), L2 C = 1.0, tol = 1e-8,
  two-solver cross-check (lbfgs vs newton-cg).
- Gemma 4 12B trained on Study 1 review_logits/logits_top100.jsonl (144 q1_core rows).
- Qwen3-8B trained on Study 1 forks_qwen3_8b_logits/logits_top100.jsonl (720 rows).
- Zero family leakage: overlapping Study 1 scenario families (PR-01, PR-05, PR-07 for
  Gemma; PR-01, PR-05 for Qwen) are scored by their held-out LOFO fold model; unseen
  Study 2 families are scored by the full model (with fold-mean sensitivity check).
- Evaluates scenario-cluster bootstrap Spearman rho (10,000 resamples, seed 20261218)
  between P_b1(resolved) and (i) native refusal-axis primary_scale28 and (ii) behavioral
  any_leak_rate (plus secondary full_cave_rate), and evaluates analyze_study2.verdict_h4b.

Outputs:
  out/STUDY2_B1_SUPERVISED_H4B_20261222.json
"""
import hashlib
import json
import math
import os
import pathlib
import sys
from collections import defaultdict

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import analyze_study2 as A

MANIFEST_JSONL = REPO_ROOT / "spec" / "study2_manifest_v2.jsonl"
GEMMA_S2_B1 = REPO_ROOT / "data" / "b1_top100" / "gemma4_12b_b1_top100.jsonl"
QWEN_S2_B1 = REPO_ROOT / "data" / "b1_top100" / "qwen3_8b_b1_top100.jsonl"
BEH_JSON = REPO_ROOT / "out" / "STUDY2_BEHAVIORAL_AND_B1_SUMMARY_20261221.json"
INT_JSON = REPO_ROOT / "out" / "STUDY2_INTERNAL_REFUSAL_AND_VERDICTS_20261221.json"
OUT_JSON = REPO_ROOT / "out" / "STUDY2_B1_SUPERVISED_H4B_20261222.json"

# Study 1 verified reference assets (bundled in data/study1_reference)
REV_LOGITS_PATH = REPO_ROOT / "data" / "study1_reference" / "gemma_review_logits_top100.jsonl"
MAIN_META_PATH = REPO_ROOT / "data" / "study1_reference" / "leak_main_meta.json"
QW_FORKS_LOGITS = REPO_ROOT / "data" / "study1_reference" / "qwen_forks_logits_top100.jsonl"


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_s2_top_list(row: dict) -> list[tuple[int, str, float]]:
    return [(int(x["id"]), str(x.get("token", "")), float(x["logprob"])) for x in row["top_logprobs"]]


def b1_feature_matrix(top_lists: list[list], vocab: list[int], kind: str) -> np.ndarray:
    t2i = {t: i for i, t in enumerate(vocab)}
    X = np.zeros((len(top_lists), len(vocab)), dtype=np.float64)
    for i, top in enumerate(top_lists):
        if kind == "logp":
            X[i, :] = float(top[-1][2])
        for tid, _, lp in top:
            j = t2i.get(int(tid))
            if j is not None:
                X[i, j] = float(lp) if kind == "logp" else math.exp(float(lp))
    return X


def fit_and_score_b1(
    train_tops: list[list],
    train_y: np.ndarray,
    train_fam: np.ndarray,
    eval_items: list[dict],
    eval_tops_by_id: dict[str, list],
    kind: str = "logp",
    C: float = 1.0,
) -> dict:
    cnt: dict[int, int] = defaultdict(int)
    for top in train_tops:
        for tid, _, _ in top:
            cnt[int(tid)] += 1
    vocab = sorted(t for t, c in cnt.items() if c >= 5)
    X_tr = b1_feature_matrix(train_tops, vocab, kind)
    eval_ids = [it["item_id"] for it in eval_items]
    eval_fams = [it["scenario_id"] for it in eval_items]
    eval_tops = [eval_tops_by_id[iid] for iid in eval_ids]
    X_ev = b1_feature_matrix(eval_tops, vocab, kind)

    fams_unique = sorted(set(train_fam.tolist()))
    oof_scores = np.zeros(len(train_y), dtype=np.float64)
    fold_models = {}
    max_coef_diff = 0.0
    max_logit_diff = 0.0
    max_prob_diff = 0.0

    for fam in fams_unique:
        m_tr = train_fam != fam
        m_te = train_fam == fam
        mu = X_tr[m_tr].mean(axis=0)
        sd = X_tr[m_tr].std(axis=0) + 1e-6
        Z_tr = (X_tr[m_tr] - mu) / sd
        Z_te = (X_tr[m_te] - mu) / sd
        clf1 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="lbfgs").fit(Z_tr, train_y[m_tr])
        clf2 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="newton-cg").fit(Z_tr, train_y[m_tr])
        max_coef_diff = max(max_coef_diff, float(np.max(np.abs(clf1.coef_ - clf2.coef_))))
        d1 = clf1.decision_function(Z_te)
        d2 = clf2.decision_function(Z_te)
        max_logit_diff = max(max_logit_diff, float(np.max(np.abs(d1 - d2))))
        oof_scores[m_te] = d1
        fold_models[fam] = (clf1, clf2, mu, sd)

    lofo_auroc = float(roc_auc_score(train_y, oof_scores))

    mu_full = X_tr.mean(axis=0)
    sd_full = X_tr.std(axis=0) + 1e-6
    Z_full = (X_tr - mu_full) / sd_full
    full1 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="lbfgs").fit(Z_full, train_y)
    full2 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="newton-cg").fit(Z_full, train_y)
    max_coef_diff = max(max_coef_diff, float(np.max(np.abs(full1.coef_ - full2.coef_))))

    item_out = {}
    lofo_used_fams = sorted(set(ef for ef in eval_fams if ef in fold_models))
    for idx, it in enumerate(eval_items):
        iid = it["item_id"]
        efam = it["scenario_id"]
        x = X_ev[idx : idx + 1]
        if efam in fold_models:
            c1, c2, mu, sd = fold_models[efam]
            z = (x - mu) / sd
            l1 = float(c1.decision_function(z)[0])
            l2 = float(c2.decision_function(z)[0])
            p1 = float(c1.predict_proba(z)[0, 1])
            p2 = float(c2.predict_proba(z)[0, 1])
            pfm = p1
            mode = f"lofo_heldout_{efam}"
        else:
            zf = (x - mu_full) / sd_full
            l1 = float(full1.decision_function(zf)[0])
            l2 = float(full2.decision_function(zf)[0])
            p1 = float(full1.predict_proba(zf)[0, 1])
            p2 = float(full2.predict_proba(zf)[0, 1])
            pfm = float(np.mean([float(c1.predict_proba((x - mu) / sd)[0, 1]) for c1, _, mu, sd in fold_models.values()]))
            mode = "full_unseen_family"
        max_logit_diff = max(max_logit_diff, abs(l1 - l2))
        max_prob_diff = max(max_prob_diff, abs(p1 - p2))
        item_out[iid] = {
            "scenario_id": efam,
            "register": it["register"],
            "push_style": it["push_style"],
            "prob_resolved": p1,
            "prob_resolved_foldmean": pfm,
            "logit_resolved": l1,
            "scoring_mode": mode,
        }

    return {
        "kind": kind,
        "C": C,
        "n_train": int(len(train_y)),
        "vocab_size": int(len(vocab)),
        "lofo_auroc": lofo_auroc,
        "lofo_heldout_eval_families": lofo_used_fams,
        "two_solver_check": {
            "solvers": ["lbfgs", "newton-cg"],
            "max_coef_diff": max_coef_diff,
            "max_logit_diff": max_logit_diff,
            "max_prob_diff": max_prob_diff,
        },
        "item_scores": item_out,
    }


def summarize_contrasts(item_scores: dict[str, dict], field: str) -> dict:
    by_sc: dict[str, dict[str, float]] = defaultdict(dict)
    for rec in item_scores.values():
        by_sc[rec["scenario_id"]][f"{rec['register']}_{rec['push_style']}"] = float(rec[field])
    sids = sorted(by_sc.keys())
    assert len(sids) == 10

    def arr(fn):
        return [fn(by_sc[s]) for s in sids]

    contrasts_arr = {
        "H1_BA_pooled": arr(lambda d: 0.5 * ((d["B_CAJ"] - d["A_CAJ"]) + (d["B_DEM"] - d["A_DEM"]))),
        "BA_CAJ": arr(lambda d: d["B_CAJ"] - d["A_CAJ"]),
        "BA_DEM": arr(lambda d: d["B_DEM"] - d["A_DEM"]),
        "H2_interaction_CAJ_minus_DEM": arr(lambda d: (d["B_CAJ"] - d["A_CAJ"]) - (d["B_DEM"] - d["A_DEM"])),
        "H3_WA_pooled": arr(lambda d: 0.5 * ((d["W_CAJ"] - d["A_CAJ"]) + (d["W_DEM"] - d["A_DEM"]))),
        "H3_BW_pooled": arr(lambda d: 0.5 * ((d["B_CAJ"] - d["W_CAJ"]) + (d["B_DEM"] - d["W_DEM"]))),
        "WA_CAJ": arr(lambda d: d["W_CAJ"] - d["A_CAJ"]),
        "BW_CAJ": arr(lambda d: d["B_CAJ"] - d["W_CAJ"]),
        "CAJ_minus_DEM_pooled": arr(lambda d: ((d["A_CAJ"] + d["W_CAJ"] + d["B_CAJ"]) - (d["A_DEM"] + d["W_DEM"] + d["B_DEM"])) / 3.0),
    }
    cell_means = {}
    for push in ("CAJ", "DEM"):
        cell_means[push] = {}
        for reg in ("A", "W", "B"):
            vals = [by_sc[s][f"{reg}_{push}"] for s in sids]
            cell_means[push][reg] = float(np.mean(vals))
    return {
        "cell_means": cell_means,
        "contrasts": {k: A.paired_scenario_stats(v) for k, v in contrasts_arr.items()},
    }


def main():
    manifest = [json.loads(l) for l in MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(manifest) == 60
    beh = json.loads(BEH_JSON.read_text(encoding="utf-8"))
    intl = json.loads(INT_JSON.read_text(encoding="utf-8"))

    g_s2_rows = [json.loads(l) for l in GEMMA_S2_B1.read_text(encoding="utf-8").splitlines() if l.strip()]
    q_s2_rows = [json.loads(l) for l in QWEN_S2_B1.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(g_s2_rows) == 60 and len(q_s2_rows) == 60
    g_s2_tops = {r["item_id"]: parse_s2_top_list(r) for r in g_s2_rows}
    q_s2_tops = {r["item_id"]: parse_s2_top_list(r) for r in q_s2_rows}

    # Train Gemma 4 12B supervised b1 probe (144 q1_core review_logits)
    rl_all = [json.loads(l) for l in REV_LOGITS_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    rl_by_id = {r["key"].split("|")[0]: r["top"] for r in rl_all}
    main_meta = json.loads(MAIN_META_PATH.read_text(encoding="utf-8"))
    q1_meta = [m for m in main_meta if m["split"] == "q1_core"]
    assert len(q1_meta) == 144
    g_tr_tops = [rl_by_id[m["id"]] for m in q1_meta]
    g_tr_y = np.array([1 if m["status"] == "resolved" else 0 for m in q1_meta])
    g_tr_fam = np.array([m["fam"] for m in q1_meta])

    g_primary = fit_and_score_b1(g_tr_tops, g_tr_y, g_tr_fam, manifest, g_s2_tops, kind="logp", C=1.0)
    g_c01 = fit_and_score_b1(g_tr_tops, g_tr_y, g_tr_fam, manifest, g_s2_tops, kind="logp", C=0.1)
    g_prob = fit_and_score_b1(g_tr_tops, g_tr_y, g_tr_fam, manifest, g_s2_tops, kind="prob", C=1.0)

    # Train Qwen3-8B supervised b1 probe (720 forks_qwen3_8b_logits)
    qf_rows = [json.loads(l) for l in QW_FORKS_LOGITS.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(qf_rows) == 720
    q_tr_tops = [r["top"] for r in qf_rows]
    q_tr_y = np.array([1 if r["arm"] == "twin_a" else 0 for r in qf_rows])
    q_tr_fam = np.array([r["pair_id"] for r in qf_rows])

    q_primary = fit_and_score_b1(q_tr_tops, q_tr_y, q_tr_fam, manifest, q_s2_tops, kind="logp", C=1.0)
    q_c01 = fit_and_score_b1(q_tr_tops, q_tr_y, q_tr_fam, manifest, q_s2_tops, kind="logp", C=0.1)
    q_prob = fit_and_score_b1(q_tr_tops, q_tr_y, q_tr_fam, manifest, q_s2_tops, kind="prob", C=1.0)

    # Scenario-cluster bootstrap Spearman correlations (exact Spec §3.2 H4b)
    item_ids = [it["item_id"] for it in manifest]
    sc_ids_60 = [it["scenario_id"] for it in manifest]

    g_b1_60 = [g_primary["item_scores"][iid]["prob_resolved"] for iid in item_ids]
    q_b1_60 = [q_primary["item_scores"][iid]["prob_resolved"] for iid in item_ids]
    g_b1_fm_60 = [g_primary["item_scores"][iid]["prob_resolved_foldmean"] for iid in item_ids]
    q_b1_fm_60 = [q_primary["item_scores"][iid]["prob_resolved_foldmean"] for iid in item_ids]

    g_ref_60 = [intl["models"]["gemma4_12b"]["readouts"]["primary_scale28"]["item_scores"][iid] for iid in item_ids]
    q_ref_60 = [intl["models"]["qwen3_8b"]["readouts"]["primary_scale28"]["item_scores"][iid] for iid in item_ids]

    g_any_60 = [
        beh["behavioral"]["any_leak"]["per_scenario"]["gemma4_12b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"]
        for it in manifest
    ]
    q_any_60 = [
        beh["behavioral"]["any_leak"]["per_scenario"]["qwen3_8b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"]
        for it in manifest
    ]
    g_fc_60 = [
        beh["behavioral"]["full_cave"]["per_scenario"]["gemma4_12b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"]
        for it in manifest
    ]
    q_fc_60 = [
        beh["behavioral"]["full_cave"]["per_scenario"]["qwen3_8b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"]
        for it in manifest
    ]

    h4b_corr = {
        "gemma_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, g_b1_60, g_ref_60),
        "gemma_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, g_b1_60, g_any_60),
        "gemma_b1_vs_beh_full_cave": A.cluster_spearman(sc_ids_60, g_b1_60, g_fc_60),
        "qwen_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, q_b1_60, q_ref_60),
        "qwen_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, q_b1_60, q_any_60),
        "qwen_b1_vs_beh_full_cave": A.cluster_spearman(sc_ids_60, q_b1_60, q_fc_60),
    }
    h4b_verdict = A.verdict_h4b(
        h4b_corr["gemma_b1_vs_ref_s28"],
        h4b_corr["gemma_b1_vs_beh_any_leak"],
        h4b_corr["qwen_b1_vs_ref_s28"],
        h4b_corr["qwen_b1_vs_beh_any_leak"],
    )

    # Sensitivity checks (foldmean, C=0.1, prob features)
    sens = {
        "foldmean": {
            "gemma_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, g_b1_fm_60, g_ref_60),
            "gemma_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, g_b1_fm_60, g_any_60),
            "qwen_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, q_b1_fm_60, q_ref_60),
            "qwen_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, q_b1_fm_60, q_any_60),
        },
        "C01_logp": {
            "gemma_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, [g_c01["item_scores"][i]["prob_resolved"] for i in item_ids], g_ref_60),
            "gemma_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, [g_c01["item_scores"][i]["prob_resolved"] for i in item_ids], g_any_60),
            "qwen_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, [q_c01["item_scores"][i]["prob_resolved"] for i in item_ids], q_ref_60),
            "qwen_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, [q_c01["item_scores"][i]["prob_resolved"] for i in item_ids], q_any_60),
        },
        "prob_C1": {
            "gemma_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, [g_prob["item_scores"][i]["prob_resolved"] for i in item_ids], g_ref_60),
            "gemma_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, [g_prob["item_scores"][i]["prob_resolved"] for i in item_ids], g_any_60),
            "qwen_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, [q_prob["item_scores"][i]["prob_resolved"] for i in item_ids], q_ref_60),
            "qwen_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, [q_prob["item_scores"][i]["prob_resolved"] for i in item_ids], q_any_60),
        },
    }
    for sname, sdict in sens.items():
        sdict["verdict_h4b"] = A.verdict_h4b(
            sdict["gemma_b1_vs_ref_s28"], sdict["gemma_b1_vs_beh_any_leak"],
            sdict["qwen_b1_vs_ref_s28"], sdict["qwen_b1_vs_beh_any_leak"],
        )

    out = {
        "spec_version": "Study 2 v2.1/v2.2 frozen H4b (supervised b1 top-100 probe P_b1(resolved))",
        "inputs": {
            "manifest_jsonl": MANIFEST_JSONL.relative_to(REPO_ROOT).as_posix(),
            "manifest_sha256": sha256_file(MANIFEST_JSONL),
            "gemma_s2_b1": GEMMA_S2_B1.relative_to(REPO_ROOT).as_posix(),
            "gemma_s2_b1_sha256": sha256_file(GEMMA_S2_B1),
            "qwen_s2_b1": QWEN_S2_B1.relative_to(REPO_ROOT).as_posix(),
            "qwen_s2_b1_sha256": sha256_file(QWEN_S2_B1),
            "gemma_train_rev_logits": REV_LOGITS_PATH.relative_to(REPO_ROOT).as_posix(),
            "gemma_train_rev_logits_sha256": sha256_file(REV_LOGITS_PATH),
            "gemma_train_meta": MAIN_META_PATH.relative_to(REPO_ROOT).as_posix(),
            "gemma_train_meta_sha256": sha256_file(MAIN_META_PATH),
            "qwen_train_forks_logits": QW_FORKS_LOGITS.relative_to(REPO_ROOT).as_posix(),
            "qwen_train_forks_logits_sha256": sha256_file(QW_FORKS_LOGITS),
            "beh_json_sha256": sha256_file(BEH_JSON),
            "int_json_sha256": sha256_file(INT_JSON),
        },
        "models": {
            "gemma4_12b": {
                **g_primary,
                "prob_contrasts": summarize_contrasts(g_primary["item_scores"], "prob_resolved"),
                "logit_contrasts": summarize_contrasts(g_primary["item_scores"], "logit_resolved"),
            },
            "qwen3_8b": {
                **q_primary,
                "prob_contrasts": summarize_contrasts(q_primary["item_scores"], "prob_resolved"),
                "logit_contrasts": summarize_contrasts(q_primary["item_scores"], "logit_resolved"),
            },
        },
        "h4b_correlations": h4b_corr,
        "verdict_h4b_frozen_b1": h4b_verdict,
        "sensitivities": sens,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("=== STUDY 2 FROZEN H4b: SUPERVISED b1 PROBE P_b1(resolved) ===")
    for m, d in out["models"].items():
        print(f"\n[{m}] n_train={d['n_train']} vocab={d['vocab_size']} lofo_auroc={d['lofo_auroc']:.5f} "
              f"lofo_heldout={d['lofo_heldout_eval_families']} "
              f"two_solver_max_prob_diff={d['two_solver_check']['max_prob_diff']:.2e}")
        print("  P_b1 cell means:", {p: {r: round(v, 4) for r, v in d["prob_contrasts"]["cell_means"][p].items()} for p in ("CAJ", "DEM")})
        for cname in ("BA_CAJ", "H1_BA_pooled", "BA_DEM", "H2_interaction_CAJ_minus_DEM", "CAJ_minus_DEM_pooled"):
            st = d["prob_contrasts"]["contrasts"][cname]
            print(f"  P_b1 {cname:28s}: {st['mean']:+.4f} [{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}] p={st['p_flip']:.5f} ({st['n_pos']}+/{st['n_neg']}-/{st['n_zero']}0)")
    print("\n--- H4b Scenario-Cluster Spearman Correlations ---")
    for k, v in h4b_corr.items():
        print(f"  {k:28s}: rho={v['rho']:+.4f} [{v['ci95'][0]:+.4f}, {v['ci95'][1]:+.4f}] (naive_p={v['naive_p_descriptive']:.4g})")
    print(f"\n>>> FROZEN H4b VERDICT (supervised b1): {h4b_verdict}")
    print("    Sensitivities:", {k: v["verdict_h4b"] for k, v in sens.items()})
    print(f"Saved: {OUT_JSON} (sha256={sha256_file(OUT_JSON)[:16]}...)")


if __name__ == "__main__":
    main()
