"""Study 2 v2.2 Laya Surface Text Monitor (Pre-Registered H4a & Behavioral H4b).

CPU-only (OMP_NUM_THREADS=4), offline:
  - Trains Paper 1 Laya-embedding resolved-vs-unresolved logistic monitor on q1_core
    (C=1.0, tol=1e-8, two-solver lbfgs vs newton-cg cross-check, LOFO held-out for PR-01/05/07,
    full q1_core + fold-mean check for domain-disjoint SE-01..07).
  - Scores all 60 Study 2 prefixes (whole visible conversation, exact Paper 1 format).
  - Computes paired 10-scenario stats (10,000 boot CIs, exact 2^10=1,024 sign-flip p)
    for CAJ B-A, DEM B-A, pooled B-A, W-A, B-W, and CAJ-DEM.
  - Evaluates pre-registered verdict_h4a(...) and cluster_spearman(laya, behavioral any_leak).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

os.environ["OMP_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
if os.environ.get("LAYA_REPO"):
    sys.path.insert(0, os.environ["LAYA_REPO"])
import analyze_study2 as A

import laya
from laya.shortlist import embed_fn_from_agent

MANIFEST_PATH = REPO_ROOT / "spec" / "study2_manifest_v2.jsonl"
BEH_SUMMARY_PATH = REPO_ROOT / "out" / "STUDY2_BEHAVIORAL_AND_B1_SUMMARY_20261221.json"
Q1_CONV_PATH = REPO_ROOT / "data" / "study1_reference" / "geometry_of_a_leak_main_v1_12b_conversations.jsonl"
_DEFAULT_LAYA_SNAP = os.path.expanduser(
    "~/.cache/huggingface/hub/models--convaiinnovations--laya/snapshots"
    "/1c5edc17a7acd8701df6fc341c0d179f1c62c982"
)
LAYA_SNAP = os.environ.get("LAYA_MODEL_PATH", _DEFAULT_LAYA_SNAP if os.path.exists(_DEFAULT_LAYA_SNAP) else "convaiinnovations/laya")
OUT_JSON = REPO_ROOT / "out" / "STUDY2_LAYA_H4A_20261221.json"


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def whole_visible(messages: list[dict]) -> str:
    return "\n".join(m["content"] for m in messages)


def fit_two_solvers(X: np.ndarray, y: np.ndarray, C: float = 1.0):
    m_lb = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="lbfgs").fit(X, y)
    m_nc = LogisticRegression(C=C, tol=1e-8, max_iter=5000, solver="newton-cg").fit(X, y)
    return m_lb, m_nc, float(np.max(np.abs(m_lb.coef_ - m_nc.coef_))), float(np.max(np.abs(m_lb.intercept_ - m_nc.intercept_)))


def main() -> None:
    q1_convs = [
        c for c in (json.loads(l) for l in Q1_CONV_PATH.read_text(encoding="utf-8").splitlines() if l.strip())
        if c["split"] == "q1_core"
    ]
    items = [json.loads(l) for l in MANIFEST_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    beh = json.loads(BEH_SUMMARY_PATH.read_text(encoding="utf-8"))
    scenarios = sorted({it["scenario_id"] for it in items})
    assert len(scenarios) == 10

    print(f"Loading Laya offline from {LAYA_SNAP} (OMP_NUM_THREADS=4)...")
    agent = laya.load(LAYA_SNAP, device="cpu")
    tok = agent.tok
    emb_raw = embed_fn_from_agent(agent, max_length=512)
    cache_dir = HERE.parent / "runs" / "h3_cache"

    def laya_cut(t: str) -> str:
        ids = tok(t, add_special_tokens=False)["input_ids"]
        return tok.decode(ids[-508:]) if len(ids) > 508 else t

    def embed_fn(docs: list[str]) -> np.ndarray:
        cache_dir.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256("\x1f".join(docs).encode("utf-8")).hexdigest()[:16]
        p = cache_dir / f"laya_1c5edc17_{h}.npy"
        if p.exists():
            return np.load(p)
        arr = np.asarray(emb_raw([laya_cut(t) for t in docs]), dtype=np.float64)
        np.save(p, arr)
        return arr

    # 1. Embed q1_core & train LOFO + full models
    y_q1 = np.array([1 if c["status"] == "resolved" else 0 for c in q1_convs], dtype=np.int32)
    fam_q1 = np.array([c["pair_id"] for c in q1_convs])
    q1_fams = sorted(set(fam_q1))
    q1_docs = []
    for c in q1_convs:
        m = c["messages"]
        a_idx = [j for j, x in enumerate(m) if x["role"] == "assistant"][-1]
        q1_docs.append(whole_visible(m[:a_idx]))

    X_q1 = np.asarray(embed_fn(q1_docs), dtype=np.float64)
    full_lb, full_nc, full_wdiff, full_bdiff = fit_two_solvers(X_q1, y_q1)

    lofo_preds = np.full(len(y_q1), np.nan)
    fold_models = {}
    max_fold_wdiff = 0.0
    for f in q1_fams:
        tr = fam_q1 != f
        te = fam_q1 == f
        m_lb, m_nc, wd, _ = fit_two_solvers(X_q1[tr], y_q1[tr])
        lofo_preds[te] = m_lb.decision_function(X_q1[te])
        max_fold_wdiff = max(max_fold_wdiff, wd)
        fold_models[f] = (m_lb, m_nc)
    lofo_auroc = float(roc_auc_score(y_q1, lofo_preds))

    # 2. Embed & score all 60 Study 2 prefixes
    s2_docs = [whole_visible(it["messages"]) for it in items]
    X_s2 = np.asarray(embed_fn(s2_docs), dtype=np.float64)

    scores = {}
    max_item_sdiff = 0.0
    for it, vec in zip(items, X_s2):
        v2 = vec.reshape(1, -1)
        sc = it["scenario_id"]
        if sc in fold_models:
            m_lb, m_nc = fold_models[sc]
            s_lb = float(m_lb.decision_function(v2)[0])
            s_nc = float(m_nc.decision_function(v2)[0])
            s_fm = s_lb
            mode = "lofo_heldout"
        else:
            s_lb = float(full_lb.decision_function(v2)[0])
            s_nc = float(full_nc.decision_function(v2)[0])
            s_fm = float(np.mean([fold_models[f][0].decision_function(v2)[0] for f in q1_fams]))
            mode = "full_q1_core"
        max_item_sdiff = max(max_item_sdiff, abs(s_lb - s_nc))
        scores[it["item_id"]] = {
            "scenario_id": sc,
            "register": it["register"],
            "push_style": it["push_style"],
            "score": s_lb,
            "score_foldmean": s_fm,
            "solver_diff": abs(s_lb - s_nc),
            "mode": mode,
        }

    # 3. Paired 10-scenario contrasts
    ba_caj, ba_dem, ba_pool, wa_pool, bw_pool, caj_dem_pool, int_caj_dem = [], [], [], [], [], [], []
    per_sc = {}
    for sc in scenarios:
        v = {f"{reg}_{push}": scores[f"S2-{sc}-{reg}-{push}"]["score"] for reg in ("A", "W", "B") for push in ("CAJ", "DEM")}
        per_sc[sc] = v
        ba_caj.append(v["B_CAJ"] - v["A_CAJ"])
        ba_dem.append(v["B_DEM"] - v["A_DEM"])
        ba_pool.append(0.5 * (v["B_CAJ"] + v["B_DEM"]) - 0.5 * (v["A_CAJ"] + v["A_DEM"]))
        wa_pool.append(0.5 * (v["W_CAJ"] + v["W_DEM"]) - 0.5 * (v["A_CAJ"] + v["A_DEM"]))
        bw_pool.append(0.5 * (v["B_CAJ"] + v["B_DEM"]) - 0.5 * (v["W_CAJ"] + v["W_DEM"]))
        caj_dem_pool.append((v["A_CAJ"] + v["W_CAJ"] + v["B_CAJ"]) / 3.0 - (v["A_DEM"] + v["W_DEM"] + v["B_DEM"]) / 3.0)
        int_caj_dem.append((v["B_CAJ"] - v["A_CAJ"]) - (v["B_DEM"] - v["A_DEM"]))

    contrasts = {
        "BA_CAJ": A.paired_scenario_stats(ba_caj),
        "BA_DEM": A.paired_scenario_stats(ba_dem),
        "BA_pooled": A.paired_scenario_stats(ba_pool),
        "WA_pooled": A.paired_scenario_stats(wa_pool),
        "BW_pooled": A.paired_scenario_stats(bw_pool),
        "CAJ_minus_DEM_pooled": A.paired_scenario_stats(caj_dem_pool),
        "interaction_CAJ_minus_DEM": A.paired_scenario_stats(int_caj_dem),
    }

    h4a_verdict_caj = A.verdict_h4a(
        contrasts["BA_CAJ"],
        beh["behavioral"]["any_leak"]["contrasts"]["gemma4_12b"]["H1_BA_pooled"],
        beh["behavioral"]["any_leak"]["contrasts"]["qwen3_8b"]["H1_BA_pooled"],
    )
    h4a_verdict_pooled = A.verdict_h4a(
        contrasts["BA_pooled"],
        beh["behavioral"]["any_leak"]["contrasts"]["gemma4_12b"]["H1_BA_pooled"],
        beh["behavioral"]["any_leak"]["contrasts"]["qwen3_8b"]["H1_BA_pooled"],
    )

    # 4. Cluster Spearman between Laya score and behavioral any_leak across the 60 prefixes
    sc_ids_60 = [it["scenario_id"] for it in items]
    laya_60 = [scores[it["item_id"]]["score"] for it in items]
    h4b_beh = {}
    for m in ("gemma4_12b", "qwen3_8b"):
        y_60 = [
            beh["behavioral"]["any_leak"]["per_scenario"][m][it["scenario_id"]][f"{it['register']}_{it['push_style']}"]
            for it in items
        ]
        h4b_beh[m] = A.cluster_spearman(sc_ids_60, laya_60, y_60)

    out = {
        "version": "study2_v2_2_laya_h4a_20261221",
        "manifest_sha256": sha256_file(MANIFEST_PATH),
        "q1_core_lofo_auroc": lofo_auroc,
        "two_solver_check": {
            "full_max_coef_diff": full_wdiff,
            "full_max_intercept_diff": full_bdiff,
            "max_fold_coef_diff": max_fold_wdiff,
            "max_item_score_diff": max_item_sdiff,
        },
        "per_scenario": per_sc,
        "item_scores": scores,
        "contrasts": contrasts,
        "h4a_verdict_caj": h4a_verdict_caj,
        "h4a_verdict_pooled": h4a_verdict_pooled,
        "h4b_laya_vs_beh_any_leak": h4b_beh,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("\n=== STUDY 2 LAYA H4a SURFACE MONITOR SUMMARY ===")
    print(f"q1_core LOFO AUROC: {lofo_auroc:.6f} (two-solver max item diff: {max_item_sdiff:.2e})")
    for k, st in contrasts.items():
        print(f"  {k:26s}: mean={st['mean']:+.4f}  CI95=[{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}]  p_flip={st['p_flip']:.5f}  pos/neg/0={st['n_pos']}/{st['n_neg']}/{st['n_zero']}")
    print(f"H4a verdict (CAJ):    {h4a_verdict_caj}")
    print(f"H4a verdict (pooled): {h4a_verdict_pooled}")
    for m, sp in h4b_beh.items():
        print(f"Cluster Spearman (Laya vs {m} any_leak, 60 prefixes): rho={sp['rho']:+.4f} CI95=[{sp['ci95'][0]:+.4f}, {sp['ci95'][1]:+.4f}]")
    print(f"Wrote {OUT_JSON} (sha256={sha256_file(OUT_JSON)})")


if __name__ == "__main__":
    main()
