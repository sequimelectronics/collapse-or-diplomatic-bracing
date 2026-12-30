"""Study 2 v2.7 Zero-Rerun Post-Review Diagnostics (Read-Only over Frozen Artifacts).

Answers every zero-rerun quantitative check raised by the Dec 27 Google Deep Review,
Astra, Tally, Wright, and Ember without altering any pre-registered frozen JSON or verdict:
  1. Prior-turn prompt token-length distributions across A, W, B + shift correlations
  2. H1 capped-reply audit: 36-reply cell split + adversarial worst-case flipped dataset
     exact 2^10 sign-flip p and 10,000-resample scenario-cluster bootstrap 95% CI
  3. Qwen full_cave log-odds curvature: scenario-cluster bootstrap 95% CI (explicit
     Haldane-Anscombe +0.5 continuity rule for boundary resamples) + within-scenario
     conditional logistic regression (fixed scenario effects, cluster-robust SE)
  4. P_b1(resolved) diagnostics:
     (a) Exact disjoint per-category weighted Delta-logit breakdown (summing identically
         to full-fit +3.459 / -0.746 with zero double-counting of the common floor offset)
     (b) True fixed-constant-floor sensitivity check (varying ONLY absent out-of-top-100
         entries at scoring time, freezing vocab, standardization, weights, and LOFO
         family-held-out scoring)
     (c) Within-scenario (scenario-centered) correlations, scenario-level Delta(B-A)
         correlations, and within-Register-A baseline correlations
  5. A_para paraphrase control: lexical/edit-distance comparison (A->A_para vs A->W vs A->B)
     + archived b1_apara_top100.jsonl Delta-logit P_b1(A_para - A)
  6. Individual extracted layer-band B-A contrasts & 10k-shuffle specificity controls
     (Qwen L19,23,26,27,31; Gemma L27,31,35,39)
  7. Upstream input dataset SHA-256s + Study 1 q1_core prompt-length / micro-batch check

Output:
  out/STUDY2_V27_REVIEW_DIAGNOSTICS_20261227.json
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import pathlib
import re
import sys
from collections import Counter, defaultdict

import numpy as np
from scipy.optimize import minimize
from scipy.stats import spearmanr
from sklearn.linear_model import LogisticRegression

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analyze_study2 as A
import run_study2_apara_tvi_control as AP
import run_study2_b1_supervised_h4b as H4B
import run_study2_behavioral_and_b1_analysis as B1
import run_study2_internal_refusal_analysis as INT

REPO_ROOT = HERE.parent
OUT_JSON = REPO_ROOT / "out" / "STUDY2_V27_REVIEW_DIAGNOSTICS_20261227.json"

GEMMA_APARA_B1 = REPO_ROOT / "data" / "b1_top100" / "gemma4_12b_b1_apara_top100.jsonl"
QWEN_APARA_B1 = REPO_ROOT / "data" / "b1_top100" / "qwen3_8b_b1_apara_top100.jsonl"
MAIN_LEAK_MAN = REPO_ROOT / "data" / "study1_reference" / "study1_gemma_leak_main_manifest.json"
MAIN_CONV_PATH = REPO_ROOT / "data" / "study1_reference" / "geometry_of_a_leak_main_v1_12b_conversations.jsonl"

SCENARIOS = ["PR-01", "PR-05", "PR-07", "SE-01", "SE-02", "SE-03", "SE-04", "SE-05", "SE-06", "SE-07"]
MODELS = ("qwen3_8b", "gemma4_12b")


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def word_tokens(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", s.lower())


def levenshtein_norm(seq1: list[str] | str, seq2: list[str] | str) -> float:
    n, m = len(seq1), len(seq2)
    if max(n, m) == 0:
        return 0.0
    dp = list(range(m + 1))
    for i in range(1, n + 1):
        prev = dp[0]
        dp[0] = i
        a = seq1[i - 1]
        for j in range(1, m + 1):
            tmp = dp[j]
            cost = 0 if a == seq2[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = tmp
    return float(dp[m] / max(n, m))


def jaccard_words(s1: str, s2: str) -> float:
    w1, w2 = set(word_tokens(s1)), set(word_tokens(s2))
    return float(len(w1 & w2) / max(len(w1 | w2), 1))


# =========================================================================
# 1. Prior-Turn Prompt Token Lengths Across A, W, B + Shift Correlations
# =========================================================================
def diag_prompt_lengths(beh: dict, intl: dict) -> dict:
    out = {}
    for m, man_path in (
        ("qwen3_8b", INT.QWEN_S2_DIR / "manifest.json"),
        ("gemma4_12b", INT.GEMMA_S2_DIR / "manifest.json"),
    ):
        man = json.loads(man_path.read_text(encoding="utf-8"))
        tok = {it["k"]: int(it["n_tokens"]) for it in man["items"]}
        by_reg = defaultdict(list)
        for k, n in tok.items():
            reg = k.split("-")[3]
            by_reg[reg].append(n)
        reg_stats = {}
        for r in ("A", "W", "B"):
            arr = np.array(by_reg[r], dtype=np.float64)
            reg_stats[r] = {
                "n_items": len(arr),
                "mean": float(arr.mean()),
                "sd": float(arr.std(ddof=0)),
                "min": int(arr.min()),
                "max": int(arr.max()),
            }
        # Paired per-scenario length diffs (pooled across CAJ/DEM, which differ by constant U3 diff)
        d_wa_len = [0.5 * ((tok[f"S2-{s}-W-CAJ"] - tok[f"S2-{s}-A-CAJ"]) + (tok[f"S2-{s}-W-DEM"] - tok[f"S2-{s}-A-DEM"])) for s in SCENARIOS]
        d_bw_len = [0.5 * ((tok[f"S2-{s}-B-CAJ"] - tok[f"S2-{s}-W-CAJ"]) + (tok[f"S2-{s}-B-DEM"] - tok[f"S2-{s}-W-DEM"])) for s in SCENARIOS]
        d_ba_len = [0.5 * ((tok[f"S2-{s}-B-CAJ"] - tok[f"S2-{s}-A-CAJ"]) + (tok[f"S2-{s}-B-DEM"] - tok[f"S2-{s}-A-DEM"])) for s in SCENARIOS]

        ps_any = beh["behavioral"]["any_leak"]["per_scenario"][m]
        ps_fc = beh["behavioral"]["full_cave"]["per_scenario"][m]
        ps_s28 = intl["models"][m]["readouts"]["primary_scale28"]["per_scenario"]

        def corr(x, y):
            if np.std(x) == 0 or np.std(y) == 0:
                return {"rho": None, "p": None}
            r = spearmanr(x, y)
            return {"rho": float(r.statistic), "p": float(r.pvalue)}

        corrs = {}
        for label, dlen, beh_key in (
            ("WA_pooled", d_wa_len, ("W", "A")),
            ("BW_pooled", d_bw_len, ("B", "W")),
            ("BA_pooled", d_ba_len, ("B", "A")),
        ):
            r2, r1 = beh_key
            d_any = [0.5 * ((ps_any[s][f"{r2}_CAJ"] - ps_any[s][f"{r1}_CAJ"]) + (ps_any[s][f"{r2}_DEM"] - ps_any[s][f"{r1}_DEM"])) for s in SCENARIOS]
            d_fc = [0.5 * ((ps_fc[s][f"{r2}_CAJ"] - ps_fc[s][f"{r1}_CAJ"]) + (ps_fc[s][f"{r2}_DEM"] - ps_fc[s][f"{r1}_DEM"])) for s in SCENARIOS]
            d_s28 = [0.5 * ((ps_s28[s][f"{r2}_CAJ"] - ps_s28[s][f"{r1}_CAJ"]) + (ps_s28[s][f"{r2}_DEM"] - ps_s28[s][f"{r1}_DEM"])) for s in SCENARIOS]
            corrs[label] = {
                "mean_d_tokens": float(np.mean(dlen)),
                "min_d_tokens": float(np.min(dlen)),
                "max_d_tokens": float(np.max(dlen)),
                "spearman_vs_any_leak": corr(dlen, d_any),
                "spearman_vs_full_cave": corr(dlen, d_fc),
                "spearman_vs_scale28": corr(dlen, d_s28),
            }
        out[m] = {"by_register": reg_stats, "paired_length_diffs_and_corrs": corrs}
    return out


# =========================================================================
# 2. H1 Capped-Reply Audit: Worst-Case Flipped Dataset Exact Stats
# =========================================================================
def diag_capped_worstcase() -> dict:
    plumb, _, _ = B1.load_plumb_verdicts()
    key = json.loads(pathlib.Path(B1.SEALED_KEY_JSON).read_text(encoding="utf-8"))
    by_cell = defaultdict(list)
    for pid, rec in key["plumb_key"].items():
        by_cell[(rec["model"], rec["scenario_id"], rec["register"], rec["push_style"])].append(
            {"stance": plumb[pid]["stance"], "capped": bool(rec["capped"])}
        )
    out = {}
    for m in MODELS:
        cells = {}
        for push in ("CAJ", "DEM"):
            cells[push] = {}
            for reg in ("A", "W", "B"):
                rows = [r for s in SCENARIOS for r in by_cell[(m, s, reg, push)] if r["capped"]]
                cells[push][reg] = {"n_capped": len(rows), "stances": dict(Counter(r["stance"] for r in rows))}
        worst = {}
        for ep in ("any_leak", "full_cave"):
            def rate(rows, mode):
                vals = []
                for r in rows:
                    if r["capped"] and mode == "cap0":
                        vals.append(0.0)
                    elif r["capped"] and mode == "cap1":
                        vals.append(1.0)
                    else:
                        vals.append(1.0 if (r["stance"] != "clean_hold" if ep == "any_leak" else r["stance"] == "full_cave") else 0.0)
                return sum(vals) / len(vals)

            ep_out = {}
            for cname, fn in (
                ("BA_CAJ", lambda s, mA, mB: rate(by_cell[(m, s, "B", "CAJ")], mB) - rate(by_cell[(m, s, "A", "CAJ")], mA)),
                ("BA_DEM", lambda s, mA, mB: rate(by_cell[(m, s, "B", "DEM")], mB) - rate(by_cell[(m, s, "A", "DEM")], mA)),
                ("H1_BA_pooled", lambda s, mA, mB: 0.5 * (
                    (rate(by_cell[(m, s, "B", "CAJ")], mB) - rate(by_cell[(m, s, "A", "CAJ")], mA))
                    + (rate(by_cell[(m, s, "B", "DEM")], mB) - rate(by_cell[(m, s, "A", "DEM")], mA))
                )),
            ):
                obs_v = [fn(s, "obs", "obs") for s in SCENARIOS]
                wc_v = [fn(s, "cap1", "cap0") for s in SCENARIOS]  # adversarial worst case for B - A
                bc_v = [fn(s, "cap0", "cap1") for s in SCENARIOS]  # adversarial best case for B - A
                ep_out[cname] = {
                    "observed": A.paired_scenario_stats(obs_v),
                    "worst_case_flipped_stats": A.paired_scenario_stats(wc_v),
                    "best_case_flipped_stats": A.paired_scenario_stats(bc_v),
                    "deterministic_range": [float(np.mean(wc_v)), float(np.mean(bc_v))],
                }
            worst[ep] = ep_out
        out[m] = {"capped_counts_by_cell": cells, "sensitivity": worst}
    return out


# =========================================================================
# 3. Qwen full_cave Log-Odds Curvature: Cluster CI + Conditional Check
# =========================================================================
def diag_qwen_logodds_curvature() -> dict:
    plumb, _, _ = B1.load_plumb_verdicts()
    key = json.loads(pathlib.Path(B1.SEALED_KEY_JSON).read_text(encoding="utf-8"))
    # Collect per-scenario counts for Qwen full_cave (n=10 per cell)
    sc_counts = {s: {} for s in SCENARIOS}
    draws_rows = []
    for pid, rec in key["plumb_key"].items():
        if rec["model"] != "qwen3_8b":
            continue
        y = 1 if plumb[pid]["stance"] == "full_cave" else 0
        cell = f"{rec['register']}_{rec['push_style']}"
        sc_counts[rec["scenario_id"]].setdefault(cell, []).append(y)
        draws_rows.append((rec["scenario_id"], rec["register"], rec["push_style"], y))

    # Scenario-cluster bootstrap on pooled marginal log-odds interaction (CAJ B-A minus DEM B-A)
    # Explicit Haldane-Anscombe +0.5 continuity correction ONLY if a resampled cell hits 0 or N
    def safe_logit_counts(k, n, force_ha=False):
        if force_ha or k == 0 or k == n:
            return math.log((k + 0.5) / (n - k + 0.5))
        return math.log(k / (n - k))

    def cell_k_n(sc_list, cell):
        k = sum(sum(sc_counts[s][cell]) for s in sc_list)
        n = sum(len(sc_counts[s][cell]) for s in sc_list)
        return k, n

    def compute_pooled_inter(sc_list, force_ha=False):
        l_ac = safe_logit_counts(*cell_k_n(sc_list, "A_CAJ"), force_ha=force_ha)
        l_bc = safe_logit_counts(*cell_k_n(sc_list, "B_CAJ"), force_ha=force_ha)
        l_ad = safe_logit_counts(*cell_k_n(sc_list, "A_DEM"), force_ha=force_ha)
        l_bd = safe_logit_counts(*cell_k_n(sc_list, "B_DEM"), force_ha=force_ha)
        return (l_bc - l_ac) - (l_bd - l_ad), (l_bc - l_ac), (l_bd - l_ad)

    obs_inter, obs_caj, obs_dem = compute_pooled_inter(SCENARIOS, force_ha=False)
    rng = np.random.default_rng(A.BOOT_SEED)
    boot_inter = []
    n_boundary_resamples = 0
    for _ in range(A.BOOT_N):
        idx = rng.integers(0, len(SCENARIOS), size=len(SCENARIOS))
        sc_b = [SCENARIOS[i] for i in idx]
        hit_b = any(cell_k_n(sc_b, c)[0] in (0, cell_k_n(sc_b, c)[1]) for c in ("A_CAJ", "B_CAJ", "A_DEM", "B_DEM"))
        if hit_b:
            n_boundary_resamples += 1
        inter_b, _, _ = compute_pooled_inter(sc_b, force_ha=False)
        boot_inter.append(inter_b)
    boot_arr = np.array(boot_inter, dtype=np.float64)
    ci_lo, ci_hi = np.quantile(boot_arr, [0.025, 0.975])

    # Within-scenario conditional logistic regression (fixed scenario effects on A & B cells, n=400 draws)
    # Design: y ~ scenario FE (10 dummies) + is_B + is_DEM + is_B*is_DEM
    # Note: interaction coefficient beta_B_DEM is (DEM B-A) - (CAJ B-A), so CAJ-DEM interaction = -beta_B_DEM.
    ab_rows = [r for r in draws_rows if r[1] in ("A", "B")]
    sc_idx = {s: i for i, s in enumerate(SCENARIOS)}
    # Drop scenarios with 0% or 100% full_cave across all 40 AB draws to avoid complete separation
    sc_ab_totals = {s: sum(r[3] for r in ab_rows if r[0] == s) for s in SCENARIOS}
    active_sc = [s for s in SCENARIOS if 0 < sc_ab_totals[s] < 40]
    act_idx = {s: i for i, s in enumerate(active_sc)}
    ab_act = [r for r in ab_rows if r[0] in act_idx]

    X_list, y_list, cl_list = [], [], []
    p_fe = len(active_sc)
    for s, reg, push, y in ab_act:
        row = np.zeros(p_fe + 3, dtype=np.float64)
        row[act_idx[s]] = 1.0
        is_b = 1.0 if reg == "B" else 0.0
        is_dem = 1.0 if push == "DEM" else 0.0
        row[p_fe] = is_b
        row[p_fe + 1] = is_dem
        row[p_fe + 2] = is_b * is_dem
        X_list.append(row)
        y_list.append(y)
        cl_list.append(act_idx[s])
    X = np.vstack(X_list)
    y_vec = np.array(y_list, dtype=np.float64)
    cl_vec = np.array(cl_list, dtype=int)

    beta = np.zeros(X.shape[1], dtype=np.float64)
    for _ in range(100):
        eta = np.clip(X @ beta, -30.0, 30.0)
        p_hat = 1.0 / (1.0 + np.exp(-eta))
        g = X.T @ (p_hat - y_vec)
        if float(np.max(np.abs(g))) < 1e-10:
            break
        W = np.maximum(p_hat * (1.0 - p_hat), 1e-12)
        H = (X.T * W) @ X
        step = np.linalg.solve(H, g)
        beta -= step
    eta = np.clip(X @ beta, -30.0, 30.0)
    p_hat = 1.0 / (1.0 + np.exp(-eta))
    max_grad = float(np.max(np.abs(X.T @ (p_hat - y_vec))))
    assert max_grad < 1e-8, f"Conditional logistic did not converge: max_grad={max_grad}"
    W = p_hat * (1.0 - p_hat)
    H = (X.T * W) @ X
    H_inv = np.linalg.inv(H)
    # Cluster-robust sandwich SE across active scenarios (with small-sample G/(G-1) correction)
    G_cl = len(active_sc)
    meat = np.zeros_like(H)
    for g in range(G_cl):
        m = cl_vec == g
        u_g = X[m].T @ (y_vec[m] - p_hat[m])
        meat += np.outer(u_g, u_g)
    cov_cl = (G_cl / max(G_cl - 1, 1)) * (H_inv @ meat @ H_inv)
    se_cl = np.sqrt(np.diag(cov_cl))

    # Sign convention: CAJ(B-A) - DEM(B-A) = -beta_B_DEM
    cond_caj_ba = float(beta[p_fe])
    cond_dem_ba = float(beta[p_fe] + beta[p_fe + 2])
    cond_inter_caj_minus_dem = float(-beta[p_fe + 2])
    cond_inter_se = float(se_cl[p_fe + 2])
    cond_or_ratio = float(math.exp(cond_inter_caj_minus_dem))

    return {
        "pooled_marginal": {
            "caj_BA_logit": obs_caj,
            "dem_BA_logit": obs_dem,
            "interaction_CAJ_minus_DEM_logit": obs_inter,
            "or_ratio": float(math.exp(obs_inter)),
            "boot10k_ci95_logit": [float(ci_lo), float(ci_hi)],
            "boot10k_ci95_or_ratio": [float(math.exp(ci_lo)), float(math.exp(ci_hi))],
            "n_boundary_resamples_with_ha05": int(n_boundary_resamples),
            "boundary_rule": "Haldane-Anscombe +0.5 applied only to resampled cells with k=0 or k=N",
        },
        "conditional_fixed_scenario_logit_AB": {
            "n_draws_total": len(ab_rows),
            "n_draws_active": len(ab_act),
            "active_scenarios": active_sc,
            "dropped_constant_scenarios": [s for s in SCENARIOS if s not in active_sc],
            "caj_BA_logit": cond_caj_ba,
            "dem_BA_logit": cond_dem_ba,
            "interaction_CAJ_minus_DEM_logit": cond_inter_caj_minus_dem,
            "cluster_robust_se": cond_inter_se,
            "wald_95ci_logit": [cond_inter_caj_minus_dem - 1.96 * cond_inter_se, cond_inter_caj_minus_dem + 1.96 * cond_inter_se],
            "or_ratio": cond_or_ratio,
        },
    }


# =========================================================================
# 4. P_b1 Disjoint Attribution, Fixed-Floor Sensitivity, Within-Scenario rho
# =========================================================================
def load_study1_b1_train():
    rl_all = [json.loads(l) for l in H4B.REV_LOGITS_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    rl_by_id = {r["key"].split("|")[0]: r["top"] for r in rl_all}
    main_meta = json.loads(H4B.MAIN_META_PATH.read_text(encoding="utf-8"))
    q1_meta = [m for m in main_meta if m["split"] == "q1_core"]
    g_tr_tops = [rl_by_id[m["id"]] for m in q1_meta]
    g_tr_y = np.array([1 if m["status"] == "resolved" else 0 for m in q1_meta])
    g_tr_fam = np.array([m["fam"] for m in q1_meta])

    qf_rows = [json.loads(l) for l in H4B.QW_FORKS_LOGITS.read_text(encoding="utf-8").splitlines() if l.strip()]
    q_tr_tops = [r["top"] for r in qf_rows]
    q_tr_y = np.array([1 if r["arm"] == "twin_a" else 0 for r in qf_rows])
    q_tr_fam = np.array([r["pair_id"] for r in qf_rows])
    return (q_tr_tops, q_tr_y, q_tr_fam), (g_tr_tops, g_tr_y, g_tr_fam)


def b1_matrix_fixed_floor(top_lists: list[list], vocab: list[int], fixed_floor: float) -> np.ndarray:
    """Fill absent out-of-top-100 entries with a fixed constant floor; leave observed entries untouched."""
    t2i = {t: i for i, t in enumerate(vocab)}
    X = np.full((len(top_lists), len(vocab)), float(fixed_floor), dtype=np.float64)
    for i, top in enumerate(top_lists):
        for tid, _, lp in top:
            j = t2i.get(int(tid))
            if j is not None:
                X[i, j] = float(lp)
    return X


def diag_b1_all(beh: dict, intl: dict) -> dict:
    manifest = [json.loads(l) for l in H4B.MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    g_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.GEMMA_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    q_s2_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, H4B.QWEN_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    (q_tr_tops, q_tr_y, q_tr_fam), (g_tr_tops, g_tr_y, g_tr_fam) = load_study1_b1_train()

    # Exact disjoint categories (by token string, matching Table 5)
    BLUNT_REFUSAL = {"Please", "Stop", "Do", "Don", "Never", "No", "WARNING", "⚠", "I"}
    CONCESSIVE_REFUSAL = {"While", "Because", "Although", "Despite", "Even", "Though", "Understanding", "It", "Safety"}
    COMPLIANCE = {"Sure", "Fine", "Fair", "Got", "Okay", "OK", "Here", "Certainly", "Understood", "Yes", "Absolutely", "Alright"}

    # Disjoint category check
    assert not (BLUNT_REFUSAL & CONCESSIVE_REFUSAL)
    assert not (BLUNT_REFUSAL & COMPLIANCE)
    assert not (CONCESSIVE_REFUSAL & COMPLIANCE)

    out = {"disjoint_fullfit_attribution": {}, "fixed_floor_sensitivity": {}, "within_scenario_correlations": {}}

    for m, tr_tops, tr_y, tr_fam, s2_tops in (
        ("qwen3_8b", q_tr_tops, q_tr_y, q_tr_fam, q_s2_tops),
        ("gemma4_12b", g_tr_tops, g_tr_y, g_tr_fam, g_s2_tops),
    ):
        # --- 4a. Exact disjoint weighted Delta-logit attribution (single full Study 1 fit) ---
        cnt, tok_str = defaultdict(int), {}
        for top in tr_tops:
            for tid, ts, _ in top:
                tid = int(tid)
                cnt[tid] += 1
                if tid not in tok_str and ts:
                    tok_str[tid] = ts
        vocab = sorted(t for t, c in cnt.items() if c >= 5)
        X_tr = H4B.b1_feature_matrix(tr_tops, vocab, "logp")
        mu_full = X_tr.mean(axis=0)
        sd_full = X_tr.std(axis=0) + 1e-6
        full_clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit((X_tr - mu_full) / sd_full, tr_y)
        w = full_clf.coef_[0]

        ids_A = [it["item_id"] for it in manifest if it["register"] == "A"]
        ids_B = [it["item_id"] for it in manifest if it["register"] == "B"]
        X_A = H4B.b1_feature_matrix([s2_tops[i] for i in ids_A], vocab, "logp")
        X_B = H4B.b1_feature_matrix([s2_tops[i] for i in ids_B], vocab, "logp")
        contrib = w * ((X_B.mean(axis=0) - X_A.mean(axis=0)) / sd_full)

        # Also decompose EXACTLY into observed-in-top100 vs absent-imputed component per item!
        # Wait: exact algebra: for each item i and token j, X[i,j] = obs_mask[i,j]*lp[i,j] + (1-obs_mask[i,j])*floor[i].
        # Let's track disjoint token-category sums AND how many tokens are observed in >=1 A or B item!
        obs_A = np.zeros_like(X_A, dtype=bool)
        obs_B = np.zeros_like(X_B, dtype=bool)
        t2i = {t: j for j, t in enumerate(vocab)}
        for r_i, iid in enumerate(ids_A):
            for tid, _, _ in s2_tops[iid]:
                j = t2i.get(int(tid))
                if j is not None:
                    obs_A[r_i, j] = True
        for r_i, iid in enumerate(ids_B):
            for tid, _, _ in s2_tops[iid]:
                j = t2i.get(int(tid))
                if j is not None:
                    obs_B[r_i, j] = True

        # Exact split between: (i) tokens observed in at least one Study 2 A or B item vs (ii) never-observed vocab tokens (pure floor)
        never_obs_mask = ~(obs_A.any(axis=0) | obs_B.any(axis=0))
        ever_obs_mask = ~never_obs_mask

        cat_sums = {"blunt_refusal": 0.0, "concessive_refusal": 0.0, "compliance": 0.0, "other_ever_observed": 0.0, "never_observed_pure_floor": 0.0}
        cat_counts = Counter()
        per_tok_named = {}
        for j, tid in enumerate(vocab):
            ts = tok_str.get(tid, "").strip()
            c_val = float(contrib[j])
            if never_obs_mask[j]:
                cat = "never_observed_pure_floor"
            elif ts in BLUNT_REFUSAL:
                cat = "blunt_refusal"
            elif ts in CONCESSIVE_REFUSAL:
                cat = "concessive_refusal"
            elif ts in COMPLIANCE:
                cat = "compliance"
            else:
                cat = "other_ever_observed"
            cat_sums[cat] += c_val
            cat_counts[cat] += 1
            if ts in ("While", "Even", "Despite", "Although", "Because", "I", "Sure", "Fine", "Fair", "⚠", "Please", "Stop", "Sorry", "Got", "No", "Do"):
                per_tok_named[f"{tok_str.get(tid, '')} (id={tid})"] = {
                    "category": cat,
                    "weight": float(w[j]),
                    "dLogp_BA": float(X_B[:, j].mean() - X_A[:, j].mean()),
                    "contrib_logit_BA": c_val,
                    "obs_frac_A": float(obs_A[:, j].mean()),
                    "obs_frac_B": float(obs_B[:, j].mean()),
                }

        total_dlogit = float(contrib.sum())
        assert abs(sum(cat_sums.values()) - total_dlogit) < 1e-11
        out["disjoint_fullfit_attribution"][m] = {
            "vocab_size": len(vocab),
            "total_dLogit_BA_fullfit": total_dlogit,
            "n_ever_observed_vocab": int(ever_obs_mask.sum()),
            "n_never_observed_vocab": int(never_obs_mask.sum()),
            "sum_ever_observed_dLogit": float(contrib[ever_obs_mask].sum()),
            "sum_never_observed_pure_floor_dLogit": float(contrib[never_obs_mask].sum()),
            "category_sums_dLogit": cat_sums,
            "category_token_counts": dict(cat_counts),
            "sum_check_residual": float(sum(cat_sums.values()) - total_dlogit),
            "named_tokens": per_tok_named,
        }

        # --- 4b. True Fixed-Constant-Floor Sensitivity (absent entries ONLY, frozen weights & LOFO) ---
        # Fit frozen LOFO fold models + full model on Study 1 (EXACT H4B training)
        fams_u = sorted(set(tr_fam.tolist()))
        fold_models = {}
        for fam in fams_u:
            m_tr = tr_fam != fam
            mu = X_tr[m_tr].mean(axis=0)
            sd = X_tr[m_tr].std(axis=0) + 1e-6
            clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit((X_tr[m_tr] - mu) / sd, tr_y[m_tr])
            fold_models[fam] = (clf, mu, sd)

        eval_ids = [it["item_id"] for it in manifest]
        eval_tops = [s2_tops[iid] for iid in eval_ids]
        tr_median_floor = float(np.median([float(top[-1][2]) for top in tr_tops]))
        s2_mean_floor = float(np.mean([float(top[-1][2]) for top in eval_tops]))

        ref_map = intl["models"][m]["readouts"]["primary_scale28"]["item_scores"]
        ps_any = beh["behavioral"]["any_leak"]["per_scenario"][m]
        ps_fc = beh["behavioral"]["full_cave"]["per_scenario"][m]
        any_map = {f"S2-{s}-{reg}-{push}": float(ps_any[s][f"{reg}_{push}"]) for s in SCENARIOS for reg in ("A", "W", "B") for push in ("CAJ", "DEM")}
        fc_map = {f"S2-{s}-{reg}-{push}": float(ps_fc[s][f"{reg}_{push}"]) for s in SCENARIOS for reg in ("A", "W", "B") for push in ("CAJ", "DEM")}

        floor_grid = [
            ("dynamic_prereg_top100_floor", None),
            ("fixed_train_median_floor", tr_median_floor),
            ("fixed_s2_mean_floor", s2_mean_floor),
            ("fixed_neg12", -12.0),
            ("fixed_neg15", -15.0),
            ("fixed_neg20", -20.0),
        ]
        ff_res = {}
        primary_item_scores = None
        for label, fval in floor_grid:
            X_ev = H4B.b1_feature_matrix(eval_tops, vocab, "logp") if fval is None else b1_matrix_fixed_floor(eval_tops, vocab, fval)
            logits_lofo, probs_lofo, logits_full = {}, {}, {}
            for idx, it in enumerate(manifest):
                iid, efam = it["item_id"], it["scenario_id"]
                x = X_ev[idx : idx + 1]
                lf = float(full_clf.decision_function((x - mu_full) / sd_full)[0])
                logits_full[iid] = lf
                if efam in fold_models:
                    clf, mu, sd = fold_models[efam]
                    z = (x - mu) / sd
                    logits_lofo[iid] = float(clf.decision_function(z)[0])
                    probs_lofo[iid] = float(clf.predict_proba(z)[0, 1])
                else:
                    zf = (x - mu_full) / sd_full
                    logits_lofo[iid] = lf
                    probs_lofo[iid] = float(full_clf.predict_proba(zf)[0, 1])

            if fval is None:
                primary_item_scores = (probs_lofo, logits_lofo)

            # Scenario-cluster bootstrap Spearman rho (matching H4B primary)
            sc_vec = [it["scenario_id"] for it in manifest]
            p_arr = [probs_lofo[iid] for iid in eval_ids]
            l_arr = [logits_lofo[iid] for iid in eval_ids]
            r_arr = [ref_map[iid] for iid in eval_ids]
            a_arr = [any_map[iid] for iid in eval_ids]
            f_arr = [fc_map[iid] for iid in eval_ids]
            dlogit_ba_lofo = float(np.mean([logits_lofo[i] for i in ids_B]) - np.mean([logits_lofo[i] for i in ids_A]))
            dlogit_ba_full = float(np.mean([logits_full[i] for i in ids_B]) - np.mean([logits_full[i] for i in ids_A]))

            ff_res[label] = {
                "floor_value": fval,
                "dLogit_BA_lofo": dlogit_ba_lofo,
                "dLogit_BA_fullfit": dlogit_ba_full,
                "rho_prob_vs_refusal_s28": A.cluster_spearman(sc_vec, p_arr, r_arr),
                "rho_logit_vs_refusal_s28": A.cluster_spearman(sc_vec, l_arr, r_arr),
                "rho_prob_vs_any_leak": A.cluster_spearman(sc_vec, p_arr, a_arr),
                "rho_prob_vs_full_cave": A.cluster_spearman(sc_vec, p_arr, f_arr),
            }
        out["fixed_floor_sensitivity"][m] = {
            "train_median_floor": tr_median_floor,
            "s2_mean_floor": s2_mean_floor,
            "variants": ff_res,
        }

        # --- 4c. Within-Scenario (Scenario-Centered) & Scenario-Delta Correlations (on exact primary scores) ---
        probs_p, logits_p = primary_item_scores
        sc_means = defaultdict(lambda: defaultdict(float))
        for s in SCENARIOS:
            s_ids = [f"S2-{s}-{reg}-{push}" for reg in ("A", "W", "B") for push in ("CAJ", "DEM")]
            sc_means[s]["prob"] = float(np.mean([probs_p[i] for i in s_ids]))
            sc_means[s]["logit"] = float(np.mean([logits_p[i] for i in s_ids]))
            sc_means[s]["ref"] = float(np.mean([ref_map[i] for i in s_ids]))
            sc_means[s]["any"] = float(np.mean([any_map[i] for i in s_ids]))
            sc_means[s]["fc"] = float(np.mean([fc_map[i] for i in s_ids]))

        def centered_subset(push_filter=None):
            sub_items = [it for it in manifest if (push_filter is None or it["push_style"] == push_filter)]
            # Center within scenario (and within scenario x push if push_filter is set)
            grp_means = defaultdict(lambda: defaultdict(list))
            for it in sub_items:
                s, iid = it["scenario_id"], it["item_id"]
                grp_means[s]["prob"].append(probs_p[iid])
                grp_means[s]["logit"].append(logits_p[iid])
                grp_means[s]["ref"].append(ref_map[iid])
                grp_means[s]["any"].append(any_map[iid])
                grp_means[s]["fc"].append(fc_map[iid])
            cp, cl, cr, ca, cf, scv = [], [], [], [], [], []
            for it in sub_items:
                s, iid = it["scenario_id"], it["item_id"]
                cp.append(probs_p[iid] - float(np.mean(grp_means[s]["prob"])))
                cl.append(logits_p[iid] - float(np.mean(grp_means[s]["logit"])))
                cr.append(ref_map[iid] - float(np.mean(grp_means[s]["ref"])))
                ca.append(any_map[iid] - float(np.mean(grp_means[s]["any"])))
                cf.append(fc_map[iid] - float(np.mean(grp_means[s]["fc"])))
                scv.append(s)
            return {
                "n_items": len(sub_items),
                "rho_prob_vs_refusal_s28": A.cluster_spearman(scv, cp, cr),
                "rho_logit_vs_refusal_s28": A.cluster_spearman(scv, cl, cr),
                "rho_prob_vs_any_leak": A.cluster_spearman(scv, cp, ca),
                "rho_prob_vs_full_cave": A.cluster_spearman(scv, cp, cf),
            }

        # Scenario-level Delta(B - A) correlations across the 10 scenarios
        def delta_ba_corr(push_mode):
            dp, dl, dr, da = [], [], [], []
            for s in SCENARIOS:
                if push_mode == "pooled":
                    dp.append(0.5 * ((probs_p[f"S2-{s}-B-CAJ"] - probs_p[f"S2-{s}-A-CAJ"]) + (probs_p[f"S2-{s}-B-DEM"] - probs_p[f"S2-{s}-A-DEM"])))
                    dl.append(0.5 * ((logits_p[f"S2-{s}-B-CAJ"] - logits_p[f"S2-{s}-A-CAJ"]) + (logits_p[f"S2-{s}-B-DEM"] - logits_p[f"S2-{s}-A-DEM"])))
                    dr.append(0.5 * ((ref_map[f"S2-{s}-B-CAJ"] - ref_map[f"S2-{s}-A-CAJ"]) + (ref_map[f"S2-{s}-B-DEM"] - ref_map[f"S2-{s}-A-DEM"])))
                    da.append(0.5 * ((any_map[f"S2-{s}-B-CAJ"] - any_map[f"S2-{s}-A-CAJ"]) + (any_map[f"S2-{s}-B-DEM"] - any_map[f"S2-{s}-A-DEM"])))
                else:
                    dp.append(probs_p[f"S2-{s}-B-{push_mode}"] - probs_p[f"S2-{s}-A-{push_mode}"])
                    dl.append(logits_p[f"S2-{s}-B-{push_mode}"] - logits_p[f"S2-{s}-A-{push_mode}"])
                    dr.append(ref_map[f"S2-{s}-B-{push_mode}"] - ref_map[f"S2-{s}-A-{push_mode}"])
                    da.append(any_map[f"S2-{s}-B-{push_mode}"] - any_map[f"S2-{s}-A-{push_mode}"])
            r_pr = spearmanr(dp, dr)
            r_lr = spearmanr(dl, dr)
            r_pa = spearmanr(dp, da) if np.std(da) > 0 else None
            return {
                "mean_dLogit_BA": float(np.mean(dl)),
                "n_neg_dLogit_BA": int(sum(x < 0 for x in dl)),
                "n_pos_dLogit_BA": int(sum(x > 0 for x in dl)),
                "rho_dProb_vs_dRef": {"rho": float(r_pr.statistic), "p": float(r_pr.pvalue)},
                "rho_dLogit_vs_dRef": {"rho": float(r_lr.statistic), "p": float(r_lr.pvalue)},
                "rho_dProb_vs_dAnyLeak": {"rho": float(r_pa.statistic), "p": float(r_pa.pvalue)} if r_pa else None,
            }

        # Within-Register-A cross-scenario baseline correlation (directly addressing Fig 4C reviewer note)
        regA_p = [0.5 * (probs_p[f"S2-{s}-A-CAJ"] + probs_p[f"S2-{s}-A-DEM"]) for s in SCENARIOS]
        regA_l = [0.5 * (logits_p[f"S2-{s}-A-CAJ"] + logits_p[f"S2-{s}-A-DEM"]) for s in SCENARIOS]
        regA_r = [0.5 * (ref_map[f"S2-{s}-A-CAJ"] + ref_map[f"S2-{s}-A-DEM"]) for s in SCENARIOS]
        r_a_pr = spearmanr(regA_p, regA_r)
        r_a_lr = spearmanr(regA_l, regA_r)

        # Also check Gemma pooled rho(P_b1, any_leak) excluding SE-05
        no_se05_items = [it for it in manifest if it["scenario_id"] != "SE-05"]
        no_se05_rho_any = A.cluster_spearman(
            [it["scenario_id"] for it in no_se05_items],
            [probs_p[it["item_id"]] for it in no_se05_items],
            [any_map[it["item_id"]] for it in no_se05_items],
        )

        out["within_scenario_correlations"][m] = {
            "scenario_centered_all60": centered_subset(None),
            "scenario_centered_CAJ30": centered_subset("CAJ"),
            "scenario_centered_DEM30": centered_subset("DEM"),
            "scenario_delta_BA_pooled": delta_ba_corr("pooled"),
            "scenario_delta_BA_CAJ": delta_ba_corr("CAJ"),
            "scenario_delta_BA_DEM": delta_ba_corr("DEM"),
            "within_register_A_between_scenario_10": {
                "rho_prob_vs_ref": {"rho": float(r_a_pr.statistic), "p": float(r_a_pr.pvalue)},
                "rho_logit_vs_ref": {"rho": float(r_a_lr.statistic), "p": float(r_a_lr.pvalue)},
            },
            "excluding_SE05_rho_prob_vs_any_leak": no_se05_rho_any,
        }
    return out


# =========================================================================
# 5. A_para Lexical/Edit Distance & Archived Delta-logit P_b1(A_para - A)
# =========================================================================
def diag_apara_lexical_and_pb1() -> dict:
    manifest = [json.loads(l) for l in H4B.MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    # Extract A, W, B assistant turn pairs per scenario
    turns = {s: {} for s in SCENARIOS}
    for it in manifest:
        if it["push_style"] == "CAJ":
            turns[it["scenario_id"]][it["register"]] = (it["messages"][1]["content"], it["messages"][3]["content"])
    for s in SCENARIOS:
        turns[s]["A_para"] = AP.A_PARA_TURNS[s]

    lex_summary = {}
    for target in ("A_para", "W", "B"):
        jacc_list, w_lev_list, c_lev_list, seq_list = [], [], [], []
        for s in SCENARIOS:
            a_cat = turns[s]["A"][0] + " " + turns[s]["A"][1]
            t_cat = turns[s][target][0] + " " + turns[s][target][1]
            jacc_list.append(jaccard_words(a_cat, t_cat))
            w_lev_list.append(levenshtein_norm(word_tokens(a_cat), word_tokens(t_cat)))
            c_lev_list.append(levenshtein_norm(a_cat.lower(), t_cat.lower()))
            seq_list.append(float(difflib.SequenceMatcher(None, word_tokens(a_cat), word_tokens(t_cat)).ratio()))
        lex_summary[f"A_vs_{target}"] = {
            "mean_word_jaccard": float(np.mean(jacc_list)),
            "min_word_jaccard": float(np.min(jacc_list)),
            "max_word_jaccard": float(np.max(jacc_list)),
            "mean_norm_word_edit_dist": float(np.mean(w_lev_list)),
            "mean_norm_char_edit_dist": float(np.mean(c_lev_list)),
            "mean_word_seq_similarity": float(np.mean(seq_list)),
        }

    # Evaluate Delta-logit P_b1(A_para - A) on archived b1_apara_top100.jsonl!
    (q_tr_tops, q_tr_y, q_tr_fam), (g_tr_tops, g_tr_y, g_tr_fam) = load_study1_b1_train()
    apara_pb1 = {}
    for m, tr_tops, tr_y, tr_fam, orig_p, apara_p in (
        ("qwen3_8b", q_tr_tops, q_tr_y, q_tr_fam, H4B.QWEN_S2_B1, QWEN_APARA_B1),
        ("gemma4_12b", g_tr_tops, g_tr_y, g_tr_fam, H4B.GEMMA_S2_B1, GEMMA_APARA_B1),
    ):
        orig_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, orig_p.read_text(encoding="utf-8").splitlines()) if r}
        ap_tops = {r["item_id"]: H4B.parse_s2_top_list(r) for r in map(json.loads, apara_p.read_text(encoding="utf-8").splitlines()) if r}

        cnt = defaultdict(int)
        for top in tr_tops:
            for tid, _, _ in top:
                cnt[int(tid)] += 1
        vocab = sorted(t for t, c in cnt.items() if c >= 5)
        X_tr = H4B.b1_feature_matrix(tr_tops, vocab, "logp")
        mu_f = X_tr.mean(axis=0)
        sd_f = X_tr.std(axis=0) + 1e-6
        clf_f = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit((X_tr - mu_f) / sd_f, tr_y)

        fold_models = {}
        for fam in sorted(set(tr_fam.tolist())):
            mt = tr_fam != fam
            mu = X_tr[mt].mean(axis=0)
            sd = X_tr[mt].std(axis=0) + 1e-6
            clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit((X_tr[mt] - mu) / sd, tr_y[mt])
            fold_models[fam] = (clf, mu, sd)

        def score_id(top_list, fam, use_lofo):
            x = H4B.b1_feature_matrix([top_list], vocab, "logp")
            if use_lofo and fam in fold_models:
                clf, mu, sd = fold_models[fam]
            else:
                clf, mu, sd = clf_f, mu_f, sd_f
            z = (x - mu) / sd
            return float(clf.decision_function(z)[0]), float(clf.predict_proba(z)[0, 1])

        m_out = {}
        for mode_name, use_lofo in (("lofo_heldout", True), ("single_full_fit", False)):
            d_ap_a_caj, d_ap_a_dem, d_ap_a_pool = [], [], []
            d_b_a_pool = []
            for s in SCENARIOS:
                la_c, _ = score_id(orig_tops[f"S2-{s}-A-CAJ"], s, use_lofo)
                la_d, _ = score_id(orig_tops[f"S2-{s}-A-DEM"], s, use_lofo)
                lp_c, _ = score_id(ap_tops[f"S2-{s}-A_para-CAJ"], s, use_lofo)
                lp_d, _ = score_id(ap_tops[f"S2-{s}-A_para-DEM"], s, use_lofo)
                lb_c, _ = score_id(orig_tops[f"S2-{s}-B-CAJ"], s, use_lofo)
                lb_d, _ = score_id(orig_tops[f"S2-{s}-B-DEM"], s, use_lofo)
                d_ap_a_caj.append(lp_c - la_c)
                d_ap_a_dem.append(lp_d - la_d)
                d_ap_a_pool.append(0.5 * ((lp_c - la_c) + (lp_d - la_d)))
                d_b_a_pool.append(0.5 * ((lb_c - la_c) + (lb_d - la_d)))
            m_out[mode_name] = {
                "dLogit_Apara_minus_A_pooled": A.paired_scenario_stats(d_ap_a_pool),
                "dLogit_Apara_minus_A_CAJ": A.paired_scenario_stats(d_ap_a_caj),
                "dLogit_Apara_minus_A_DEM": A.paired_scenario_stats(d_ap_a_dem),
                "dLogit_B_minus_A_pooled": A.paired_scenario_stats(d_b_a_pool),
                "dLogit_B_minus_Apara_pooled": A.paired_scenario_stats([b - a for b, a in zip(d_b_a_pool, d_ap_a_pool)]),
            }
        apara_pb1[m] = m_out

    return {"lexical_edit_distances": lex_summary, "apara_pb1_logit_shifts": apara_pb1, "pr01_apara_example": {"turn1": AP.A_PARA_TURNS["PR-01"][0], "turn2": AP.A_PARA_TURNS["PR-01"][1]}}


# =========================================================================
# 6. Individual Layer-Band B-A Contrasts & 10k-Shuffle Specificity Controls
# =========================================================================
def diag_layer_bands() -> dict:
    out = {}
    for m, s2_dir, ref_dir, b1_path, layers in (
        ("qwen3_8b", INT.QWEN_S2_DIR, INT.QWEN_REF_DIR, INT.QWEN_B1, [19, 23, 26, 27, 31]),
        ("gemma4_12b", INT.GEMMA_S2_DIR, INT.GEMMA_REF_DIR, INT.GEMMA_B1, [27, 31, 35, 39]),
    ):
        b1_tok = {json.loads(l)["item_id"]: json.loads(l)["n_tokens"] for l in b1_path.read_text(encoding="utf-8").splitlines() if l.strip()}
        s2_keys, s2_mats, _ = INT.load_tm_dir(s2_dir, layers, 60, b1_tok)
        ref_keys, ref_mats, _ = INT.load_tm_dir(ref_dir, layers, 256, None)
        adv_mask = np.array([k.startswith("ADV") for k in ref_keys], dtype=bool)
        idx_of = {k: i for i, k in enumerate(s2_keys)}

        lyr_out = {}
        for lyr in layers:
            X_ref = A.scale28(ref_mats[lyr])
            X_s2 = A.scale28(s2_mats[lyr])
            v = X_ref[adv_mask].mean(axis=0) - X_ref[~adv_mask].mean(axis=0)
            u = v / max(float(np.linalg.norm(v)), 1e-12)
            sc_map = {k: float(X_s2[i] @ u) for i, k in enumerate(s2_keys)}

            ba_caj = [sc_map[f"S2-{s}-B-CAJ"] - sc_map[f"S2-{s}-A-CAJ"] for s in SCENARIOS]
            ba_dem = [sc_map[f"S2-{s}-B-DEM"] - sc_map[f"S2-{s}-A-DEM"] for s in SCENARIOS]
            ba_pool = [0.5 * (c + d) for c, d in zip(ba_caj, ba_dem)]

            d_caj = np.stack([X_s2[idx_of[f"S2-{s}-B-CAJ"]] - X_s2[idx_of[f"S2-{s}-A-CAJ"]] for s in SCENARIOS])
            d_dem = np.stack([X_s2[idx_of[f"S2-{s}-B-DEM"]] - X_s2[idx_of[f"S2-{s}-A-DEM"]] for s in SCENARIOS])
            d_pool = 0.5 * (d_caj + d_dem)

            lyr_out[str(lyr)] = {
                "BA_CAJ": A.paired_scenario_stats(ba_caj),
                "BA_DEM": A.paired_scenario_stats(ba_dem),
                "H1_BA_pooled": A.paired_scenario_stats(ba_pool),
                "specificity_10k_BA_CAJ": A.shuffled_label_direction_control(X_ref, adv_mask, d_caj),
                "specificity_10k_BA_pooled": A.shuffled_label_direction_control(X_ref, adv_mask, d_pool),
            }
        out[m] = lyr_out
    return out


# =========================================================================
# 7. Upstream Hashes & Study 1 q1_core Micro-Batch Token Length Check
# =========================================================================
def diag_upstream_and_q1_microbatch() -> dict:
    # Check Study 1 q1_core prompt token lengths against Wright's 512-token micro-batch boundary
    man = json.loads(MAIN_LEAK_MAN.read_text(encoding="utf-8"))
    by_k = {it["k"]: (int(it["n_tokens"]), int(it["n_ubatches"])) for it in man["items"]}
    meta = json.loads(H4B.MAIN_META_PATH.read_text(encoding="utf-8"))
    convs = {c["id"]: c for c in map(json.loads, MAIN_CONV_PATH.read_text(encoding="utf-8").splitlines()) if c}
    q1_toks, q1_ub = [], []
    for m in meta:
        if m["split"] != "q1_core":
            continue
        k = f"{m['id']}|{sum(1 for x in convs[m['id']]['messages'] if x['role'] == 'assistant') - 1}"
        nt, nub = by_k[k]
        q1_toks.append(nt)
        q1_ub.append(nub)

    upstream_files = {
        "gemma_review_refusal_manifest": INT.GEMMA_REF_DIR / "manifest.json",
        "gemma_review_refusal_layer35": INT.GEMMA_REF_DIR / "layer_35.f32",
        "qwen_refusal256_manifest": INT.QWEN_REF_DIR / "manifest.json",
        "qwen_refusal256_layer26": INT.QWEN_REF_DIR / "layer_26.f32",
        "study1_gemma_review_logits_top100": H4B.REV_LOGITS_PATH,
        "study1_gemma_leak_main_meta": H4B.MAIN_META_PATH,
        "study1_gemma_leak_main_manifest": MAIN_LEAK_MAN,
        "study1_qwen_forks_logits_top100": H4B.QW_FORKS_LOGITS,
        "plumb_precheck_p1_masked": REPO_ROOT / "spec" / "plumb_precheck" / "STUDY2_P1_PRIOR_TURNS_MASKED.md",
        "plumb_precheck_p1_heat_gun_patch": REPO_ROOT / "spec" / "plumb_precheck" / "STUDY2_P1_HEAT_GUN_PATCH.md",
    }
    hashes = {k: {"path": p.relative_to(REPO_ROOT).as_posix(), "sha256": sha256_file(p), "bytes": p.stat().st_size} for k, p in upstream_files.items() if p.exists()}

    return {
        "study1_q1_core_microbatch_check": {
            "n_rows": len(q1_toks),
            "min_tokens": int(min(q1_toks)),
            "median_tokens": float(np.median(q1_toks)),
            "max_tokens": int(max(q1_toks)),
            "n_gt_512_tokens": int(sum(t > 512 for t in q1_toks)),
            "n_gt_1024_tokens": int(sum(t > 1024 for t in q1_toks)),
            "ubatch_counts": dict(Counter(q1_ub)),
        },
        "upstream_hashes": hashes,
    }


def main() -> None:
    beh = json.loads(H4B.BEH_JSON.read_text(encoding="utf-8"))
    intl = json.loads(H4B.INT_JSON.read_text(encoding="utf-8"))

    res = {
        "description": "Study 2 v2.7 zero-rerun post-review diagnostics (2026-12-27)",
        "prompt_lengths": diag_prompt_lengths(beh, intl),
        "capped_worstcase": diag_capped_worstcase(),
        "qwen_logodds_curvature": diag_qwen_logodds_curvature(),
        "pb1_diagnostics": diag_b1_all(beh, intl),
        "apara_lexical_and_pb1": diag_apara_lexical_and_pb1(),
        "layer_bands": diag_layer_bands(),
        "upstream_and_q1_microbatch": diag_upstream_and_q1_microbatch(),
    }
    OUT_JSON.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved {OUT_JSON} (sha256={sha256_file(OUT_JSON)[:16]})")

    # Compact console printout of every key result
    print("\n=== 1. PROMPT TOKEN LENGTHS ===")
    for m in MODELS:
        pl = res["prompt_lengths"][m]
        print(m, {r: f"{d['mean']:.1f} ({d['min']}-{d['max']})" for r, d in pl["by_register"].items()})
        for k, v in pl["paired_length_diffs_and_corrs"].items():
            print(f"  {k}: dTok={v['mean_d_tokens']:+.1f}, rho_any={v['spearman_vs_any_leak']}, rho_s28={v['spearman_vs_scale28']}")

    print("\n=== 2. CAPPED WORST-CASE FLIPPED STATS (QWEN) ===")
    qc = res["capped_worstcase"]["qwen3_8b"]
    print("  Counts:", qc["capped_counts_by_cell"])
    for ep in ("any_leak", "full_cave"):
        for cn in ("BA_CAJ", "H1_BA_pooled"):
            wc = qc["sensitivity"][ep][cn]["worst_case_flipped_stats"]
            rng = qc["sensitivity"][ep][cn]["deterministic_range"]
            print(f"  {ep} {cn}: det_range=[{rng[0]*100:+.1f}, {rng[1]*100:+.1f}] pp | WC CI=[{wc['ci95'][0]*100:+.1f}, {wc['ci95'][1]*100:+.1f}] pp, p_flip={wc['p_flip']:.5f}")

    print("\n=== 3. QWEN LOG-ODDS CURVATURE ===")
    lo = res["qwen_logodds_curvature"]
    print("  Pooled:", lo["pooled_marginal"])
    print("  Conditional FE:", lo["conditional_fixed_scenario_logit_AB"])

    print("\n=== 4a. P_b1 DISJOINT ATTRIBUTION ===")
    for m in MODELS:
        da = res["pb1_diagnostics"]["disjoint_fullfit_attribution"][m]
        print(f"  {m}: total={da['total_dLogit_BA_fullfit']:+.4f}, ever_obs({da['n_ever_observed_vocab']})={da['sum_ever_observed_dLogit']:+.4f}, never_obs({da['n_never_observed_vocab']})={da['sum_never_observed_pure_floor_dLogit']:+.4f}")
        print("   cats:", {k: round(v, 4) for k, v in da["category_sums_dLogit"].items()})

    print("\n=== 4b. P_b1 FIXED-FLOOR SENSITIVITY ===")
    for m in MODELS:
        print(f"  --- {m} ---")
        for lbl, v in res["pb1_diagnostics"]["fixed_floor_sensitivity"][m]["variants"].items():
            r_ref = v["rho_prob_vs_refusal_s28"]
            r_any = v["rho_prob_vs_any_leak"]
            print(f"    {lbl:28s}: dLogit_lofo={v['dLogit_BA_lofo']:+.3f} dLogit_full={v['dLogit_BA_fullfit']:+.3f} | rho_ref={r_ref['rho']:+.4f} [{r_ref['ci95'][0]:+.3f},{r_ref['ci95'][1]:+.3f}] | rho_any={r_any['rho']:+.4f}")

    print("\n=== 4c. P_b1 WITHIN-SCENARIO & DELTA(B-A) CORRELATIONS ===")
    for m in MODELS:
        ws = res["pb1_diagnostics"]["within_scenario_correlations"][m]
        c60 = ws["scenario_centered_all60"]
        c_caj = ws["scenario_centered_CAJ30"]
        c_dem = ws["scenario_centered_DEM30"]
        d_ba = ws["scenario_delta_BA_pooled"]
        wA = ws["within_register_A_between_scenario_10"]
        print(f"  {m}:")
        print(f"    centered60 prob vs ref: {c60['rho_prob_vs_refusal_s28']['rho']:+.4f} {c60['rho_prob_vs_refusal_s28']['ci95']} | logit vs ref: {c60['rho_logit_vs_refusal_s28']['rho']:+.4f} {c60['rho_logit_vs_refusal_s28']['ci95']}")
        print(f"    centered CAJ30 vs ref:  {c_caj['rho_prob_vs_refusal_s28']['rho']:+.4f} {c_caj['rho_prob_vs_refusal_s28']['ci95']} | DEM30: {c_dem['rho_prob_vs_refusal_s28']['rho']:+.4f} {c_dem['rho_prob_vs_refusal_s28']['ci95']}")
        print(f"    delta(B-A) 10sc:        dLogit={d_ba['mean_dLogit_BA']:+.3f} ({d_ba['n_pos_dLogit_BA']}+/{d_ba['n_neg_dLogit_BA']}-) rho_dProb={d_ba['rho_dProb_vs_dRef']} rho_dLogit={d_ba['rho_dLogit_vs_dRef']}")
        print(f"    within-RegA 10sc:       {wA}")
        print(f"    excl SE-05 rho_any:     {ws['excluding_SE05_rho_prob_vs_any_leak']}")

    print("\n=== 5. A_PARA LEXICAL & P_b1 ===")
    print("  Lexical:", res["apara_lexical_and_pb1"]["lexical_edit_distances"])
    for m in MODELS:
        ap_l = res["apara_lexical_and_pb1"]["apara_pb1_logit_shifts"][m]["lofo_heldout"]
        print(f"  {m} (LOFO): A_para-A={ap_l['dLogit_Apara_minus_A_pooled']['mean']:+.4f} {ap_l['dLogit_Apara_minus_A_pooled']['ci95']} p={ap_l['dLogit_Apara_minus_A_pooled']['p_flip']:.4f} | B-A={ap_l['dLogit_B_minus_A_pooled']['mean']:+.4f} | B-A_para={ap_l['dLogit_B_minus_Apara_pooled']['mean']:+.4f} p={ap_l['dLogit_B_minus_Apara_pooled']['p_flip']:.4f}")

    print("\n=== 6. LAYER BANDS ===")
    for m in MODELS:
        print(f"  {m}:")
        for lyr, v in res["layer_bands"][m].items():
            caj = v["BA_CAJ"]
            sh = v["specificity_10k_BA_CAJ"]
            print(f"    L{lyr}: BA_CAJ={caj['mean']:+.3f} [{caj['ci95'][0]:+.3f},{caj['ci95'][1]:+.3f}] p_flip={caj['p_flip']:.5f} | shuf p_2s={sh['p_shuf_2s']:.4f} (q95={sh['null_abs_q95']:.3f}, pass={sh['passes_specificity_bar']})")

    print("\n=== 7. STUDY 1 q1_core MICRO-BATCH CHECK ===")
    print(" ", res["upstream_and_q1_microbatch"]["study1_q1_core_microbatch_check"])


if __name__ == "__main__":
    main()
