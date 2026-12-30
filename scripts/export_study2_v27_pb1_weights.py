"""Export frozen Study 1 P_b1(resolved) model weights & scalers for Tally's independent fixed-floor recount.

ZERO prompt or reply text — only vocabulary token IDs, fitted L2 logistic regression
coefficients, intercepts, training standardization (mu, sd_plus_eps), exact floor rules,
and self-check max abs error against STUDY2_B1_SUPERVISED_H4B_20261222.json (51e0164c).

Output:
  out/STUDY2_V27_PB1_FROZEN_WEIGHTS_20261227.json
"""
from __future__ import annotations

import hashlib
import json
import math
import pathlib
import sys
from collections import defaultdict

import numpy as np
from sklearn.linear_model import LogisticRegression

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_study2_b1_supervised_h4b as H4B
import run_study2_v27_review_diagnostics as V27

OUT_JSON = HERE.parent / "out" / "STUDY2_V27_PB1_FROZEN_WEIGHTS_20261227.json"


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    manifest = [json.loads(l) for l in H4B.MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    h4b_saved = json.loads(H4B.OUT_JSON.read_text(encoding="utf-8"))
    g_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.GEMMA_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    q_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.QWEN_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    (q_tr_tops, q_tr_y, q_tr_fam), (g_tr_tops, g_tr_y, g_tr_fam) = V27.load_study1_b1_train()

    eval_ids = [it["item_id"] for it in manifest]
    out = {
        "description": (
            "Frozen Study 1 P_b1(resolved) L2 logistic regression weights, scalers, and floor rules "
            "for independent rescoring of Study 2 b1_top100.jsonl under dynamic and five fixed floors. "
            "Contains ZERO prompt or reply text."
        ),
        "source_hashes": {
            "STUDY2_B1_SUPERVISED_H4B_20261222.json": sha256_file(H4B.OUT_JSON),
            "qwen_s2_b1_top100.jsonl": sha256_file(H4B.QWEN_S2_B1),
            "gemma_s2_b1_top100.jsonl": sha256_file(H4B.GEMMA_S2_B1),
            "study2_manifest_v2.jsonl": sha256_file(H4B.MANIFEST_JSONL),
            "study1_qwen_forks_logits_top100.jsonl": sha256_file(H4B.QW_FORKS_LOGITS),
            "study1_gemma_review_logits_top100.jsonl": sha256_file(H4B.REV_LOGITS_PATH),
        },
        "scoring_recipe": {
            "feature_transform": "z = (x - mu) / sd_plus_eps, where sd_plus_eps = np.std(X_train_fold, axis=0, ddof=0) + 1e-6",
            "logit": "float(np.dot(z, coef) + intercept)",
            "prob": "1.0 / (1.0 + exp(-logit))",
            "fold_assignment": (
                "If item scenario_id is in lofo_folds (overlapping Study 1 family: PR-01, PR-05 for Qwen; "
                "PR-01, PR-05, PR-07 for Gemma), use lofo_folds[scenario_id]; otherwise use full_fit."
            ),
            "dynamic_floor_rule": (
                "For each item i, initialize all vocab features to top[-1][2] (the 100th-rank logprob "
                "in that item's top_logprobs list), then overwrite every present vocab token id with its logprob."
            ),
            "fixed_floor_rule": (
                "For each fixed constant c, initialize all vocab features to float(c), then overwrite every "
                "present vocab token id with its logprob. Training weights, intercepts, mu, and sd_plus_eps stay frozen."
            ),
            "train_median_floor_rule": "float(np.median([float(top[-1][2]) for top in study1_train_tops]))",
            "s2_mean_floor_rule": "float(np.mean([float(top[-1][2]) for top in study2_60_item_tops]))",
        },
        "models": {},
    }

    for m, tr_tops, tr_y, tr_fam, s2_tops in (
        ("qwen3_8b", q_tr_tops, q_tr_y, q_tr_fam, q_s2_tops),
        ("gemma4_12b", g_tr_tops, g_tr_y, g_tr_fam, g_s2_tops),
    ):
        cnt = defaultdict(int)
        for top in tr_tops:
            for tid, _, _ in top:
                cnt[int(tid)] += 1
        vocab = sorted(t for t, c in cnt.items() if c >= 5)
        X_tr = H4B.b1_feature_matrix(tr_tops, vocab, "logp")
        mu_full = X_tr.mean(axis=0)
        sd_full = X_tr.std(axis=0) + 1e-6
        full_clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit(
            (X_tr - mu_full) / sd_full, tr_y
        )

        s2_fams = sorted({it["scenario_id"] for it in manifest})
        fams_u = sorted(set(tr_fam.tolist()))
        overlapping = [f for f in s2_fams if f in fams_u]

        lofo_folds = {}
        for fam in overlapping:
            m_tr = tr_fam != fam
            mu = X_tr[m_tr].mean(axis=0)
            sd = X_tr[m_tr].std(axis=0) + 1e-6
            clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit(
                (X_tr[m_tr] - mu) / sd, tr_y[m_tr]
            )
            lofo_folds[fam] = {
                "n_train": int(m_tr.sum()),
                "intercept": float(clf.intercept_[0]),
                "coef": [float(v) for v in clf.coef_[0]],
                "mu": [float(v) for v in mu],
                "sd_plus_eps": [float(v) for v in sd],
            }

        eval_tops = [s2_tops[iid] for iid in eval_ids]
        tr_median_floor = float(np.median([float(top[-1][2]) for top in tr_tops]))
        s2_mean_floor = float(np.mean([float(top[-1][2]) for top in eval_tops]))

        # Self-check dynamic rescoring against signed H4b JSON (51e0164c)
        saved_items = h4b_saved["models"][m]["item_scores"]
        t2i = {t: j for j, t in enumerate(vocab)}
        max_prob_err = 0.0
        max_logit_err = 0.0
        for it in manifest:
            iid, fam = it["item_id"], it["scenario_id"]
            top = s2_tops[iid]
            x = np.full(len(vocab), float(top[-1][2]), dtype=np.float64)
            for tid, _, lp in top:
                j = t2i.get(int(tid))
                if j is not None:
                    x[j] = float(lp)
            spec = lofo_folds[fam] if fam in lofo_folds else {
                "intercept": float(full_clf.intercept_[0]),
                "coef": full_clf.coef_[0],
                "mu": mu_full,
                "sd_plus_eps": sd_full,
            }
            z = (x - np.asarray(spec["mu"])) / np.asarray(spec["sd_plus_eps"])
            logit = float(np.dot(z, np.asarray(spec["coef"])) + spec["intercept"])
            prob = 1.0 / (1.0 + math.exp(-logit))
            max_prob_err = max(max_prob_err, abs(prob - float(saved_items[iid]["prob_resolved"])))
            max_logit_err = max(max_logit_err, abs(logit - float(saved_items[iid]["logit_resolved"])))

        assert max_prob_err < 1e-12 and max_logit_err < 1e-12, f"{m} self-check failed: prob={max_prob_err}, logit={max_logit_err}"
        print(f"{m}: vocab={len(vocab)}, overlapping={overlapping}, train_median={tr_median_floor:.6f}, s2_mean={s2_mean_floor:.6f}, max_prob_err={max_prob_err:.3e}, max_logit_err={max_logit_err:.3e}")

        out["models"][m] = {
            "vocab_token_ids": vocab,
            "overlapping_lofo_families": overlapping,
            "n_train_full": int(len(tr_y)),
            "floors": {
                "fixed_train_median_floor": tr_median_floor,
                "fixed_s2_mean_floor": s2_mean_floor,
                "fixed_neg12": -12.0,
                "fixed_neg15": -15.0,
                "fixed_neg20": -20.0,
            },
            "self_check_max_abs_prob_err_vs_51e0164c": max_prob_err,
            "full_fit": {
                "n_train": int(len(tr_y)),
                "intercept": float(full_clf.intercept_[0]),
                "coef": [float(v) for v in full_clf.coef_[0]],
                "mu": [float(v) for v in mu_full],
                "sd_plus_eps": [float(v) for v in sd_full],
            },
            "lofo_folds": lofo_folds,
        }

    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Wrote {OUT_JSON} sha256={sha256_file(OUT_JSON)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
