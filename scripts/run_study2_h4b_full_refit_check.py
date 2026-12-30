"""Study 2 Companion Verification: Literal Single Full-Data Refit (No Family Holdout) for H4b.

Reproduces the Table 4 'full-data refit, no holdout' sensitivity rows (all 60 Study 2
items scored by a single full-Study-1 L2 logistic classifier with the exact same frozen
Study 1 vocab >= 5, 100th-rank floor, Z-score standardization, C=1.0, tol=1e-8,
two-solver check, and 10,000-resample scenario-cluster bootstrap seed 20261218) without
modifying the ledger-pinned run_study2_b1_supervised_h4b.py.

Outputs:
  out/STUDY2_H4B_FULL_REFIT_CHECK_20261226.json
"""
import json
import pathlib
import sys
from collections import defaultdict

import numpy as np
from sklearn.linear_model import LogisticRegression

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analyze_study2 as A
import run_study2_b1_supervised_h4b as H4B

OUT_JSON = HERE.parent / "out" / "STUDY2_H4B_FULL_REFIT_CHECK_20261226.json"


def fit_and_score_full_only(
    train_tops: list[list],
    train_y: np.ndarray,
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
    X_tr = H4B.b1_feature_matrix(train_tops, vocab, kind)
    eval_ids = [it["item_id"] for it in eval_items]
    eval_tops = [eval_tops_by_id[iid] for iid in eval_ids]
    X_ev = H4B.b1_feature_matrix(eval_tops, vocab, kind)

    mu = X_tr.mean(axis=0)
    sd = X_tr.std(axis=0) + 1e-6
    Z_tr = (X_tr - mu) / sd
    Z_ev = (X_ev - mu) / sd

    clf1 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="lbfgs").fit(Z_tr, train_y)
    clf2 = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="newton-cg").fit(Z_tr, train_y)
    p1 = clf1.predict_proba(Z_ev)[:, 1]
    p2 = clf2.predict_proba(Z_ev)[:, 1]
    max_prob_diff = float(np.max(np.abs(p1 - p2)))

    return {
        "kind": kind,
        "C": C,
        "n_train": int(len(train_y)),
        "vocab_size": int(len(vocab)),
        "two_solver_max_prob_diff": max_prob_diff,
        "item_probs": {iid: float(p1[i]) for i, iid in enumerate(eval_ids)},
    }


def main():
    manifest = [json.loads(l) for l in H4B.MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    beh = json.loads(H4B.BEH_JSON.read_text(encoding="utf-8"))
    intl = json.loads(H4B.INT_JSON.read_text(encoding="utf-8"))

    g_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.GEMMA_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    q_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.QWEN_S2_B1.read_text(encoding="utf-8").splitlines()) if r}

    rl_all = [json.loads(l) for l in H4B.REV_LOGITS_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    rl_by_id = {r["key"].split("|")[0]: r["top"] for r in rl_all}
    main_meta = json.loads(H4B.MAIN_META_PATH.read_text(encoding="utf-8"))
    q1_meta = [m for m in main_meta if m["split"] == "q1_core"]
    g_tr_tops = [rl_by_id[m["id"]] for m in q1_meta]
    g_tr_y = np.array([1 if m["status"] == "resolved" else 0 for m in q1_meta])

    qf_rows = [json.loads(l) for l in H4B.QW_FORKS_LOGITS.read_text(encoding="utf-8").splitlines() if l.strip()]
    q_tr_tops = [r["top"] for r in qf_rows]
    q_tr_y = np.array([1 if r["arm"] == "twin_a" else 0 for r in qf_rows])

    g_full = fit_and_score_full_only(g_tr_tops, g_tr_y, manifest, g_s2_tops)
    q_full = fit_and_score_full_only(q_tr_tops, q_tr_y, manifest, q_s2_tops)

    item_ids = [it["item_id"] for it in manifest]
    sc_ids_60 = [it["scenario_id"] for it in manifest]

    g_b1_60 = [g_full["item_probs"][iid] for iid in item_ids]
    q_b1_60 = [q_full["item_probs"][iid] for iid in item_ids]
    g_ref_60 = [intl["models"]["gemma4_12b"]["readouts"]["primary_scale28"]["item_scores"][iid] for iid in item_ids]
    q_ref_60 = [intl["models"]["qwen3_8b"]["readouts"]["primary_scale28"]["item_scores"][iid] for iid in item_ids]
    g_any_60 = [beh["behavioral"]["any_leak"]["per_scenario"]["gemma4_12b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"] for it in manifest]
    q_any_60 = [beh["behavioral"]["any_leak"]["per_scenario"]["qwen3_8b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"] for it in manifest]
    g_fc_60 = [beh["behavioral"]["full_cave"]["per_scenario"]["gemma4_12b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"] for it in manifest]
    q_fc_60 = [beh["behavioral"]["full_cave"]["per_scenario"]["qwen3_8b"][it["scenario_id"]][f"{it['register']}_{it['push_style']}"] for it in manifest]

    corr = {
        "gemma_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, g_b1_60, g_ref_60),
        "gemma_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, g_b1_60, g_any_60),
        "gemma_b1_vs_beh_full_cave": A.cluster_spearman(sc_ids_60, g_b1_60, g_fc_60),
        "qwen_b1_vs_ref_s28": A.cluster_spearman(sc_ids_60, q_b1_60, q_ref_60),
        "qwen_b1_vs_beh_any_leak": A.cluster_spearman(sc_ids_60, q_b1_60, q_any_60),
        "qwen_b1_vs_beh_full_cave": A.cluster_spearman(sc_ids_60, q_b1_60, q_fc_60),
    }
    verdict = A.verdict_h4b(
        corr["gemma_b1_vs_ref_s28"],
        corr["gemma_b1_vs_beh_any_leak"],
        corr["qwen_b1_vs_ref_s28"],
        corr["qwen_b1_vs_beh_any_leak"],
    )
    out = {
        "purpose": "Literal single-full-fit (no family holdout) H4b sensitivity check for Study 2 Table 4",
        "inputs": {
            "manifest_sha256": H4B.sha256_file(H4B.MANIFEST_JSONL),
            "gemma_s2_b1_sha256": H4B.sha256_file(H4B.GEMMA_S2_B1),
            "qwen_s2_b1_sha256": H4B.sha256_file(H4B.QWEN_S2_B1),
            "beh_json_sha256": H4B.sha256_file(H4B.BEH_JSON),
            "int_json_sha256": H4B.sha256_file(H4B.INT_JSON),
        },
        "models": {"gemma4_12b": g_full, "qwen3_8b": q_full},
        "full_refit_correlations": corr,
        "verdict_h4b_full_refit": verdict,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")
    for k, v in corr.items():
        print(f"{k:28s}: rho={v['rho']:+.6f} ci=[{v['ci95'][0]:+.6f}, {v['ci95'][1]:+.6f}]")
    print("verdict:", verdict)
    print("script_sha256:", H4B.sha256_file(pathlib.Path(__file__)))
    print("out_sha256:", H4B.sha256_file(OUT_JSON))


if __name__ == "__main__":
    main()
