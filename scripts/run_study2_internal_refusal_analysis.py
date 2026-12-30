"""Study 2 v2.2 Native Internal Refusal-Direction & Full Spec v2.2 Decision-Table Analysis.

Computes pre-registered label-free Arditi refusal-direction projections (ADV - ALP, 256 items)
from native tm-layer-readings.exe hidden states on both Gemma 4 12B (L35 primary, [27,31,35,39] band)
and Qwen3-8B (L26 primary, [19,23,27,31] band), plus:
  - Paired 10-scenario contrasts (10,000 boot CIs, exact 2^10=1,024 sign-flip p) for H1, H2, H3
  - Tally's 10,000-shuffle direction-specificity control on B-A (pooled, CAJ, DEM; raw & scale28)
  - H4b scenario-cluster Spearman rho (refusal projection vs Laya monitor, if Laya JSON exists)
  - Exact frozen Spec v2.1/v2.2 decision-table verdicts (verdict_h1, verdict_h2, verdict_h3, verdict_h4a, verdict_h4b)
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys

os.environ["OMP_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import analyze_study2 as A

GEMMA_S2_DIR = REPO_ROOT / "data" / "layer_readings" / "gemma4_12b_study2"
QWEN_S2_DIR = REPO_ROOT / "data" / "layer_readings" / "qwen3_8b_study2"
GEMMA_REF_DIR = REPO_ROOT / "data" / "layer_readings" / "gemma4_12b_refusal256"
QWEN_REF_DIR = REPO_ROOT / "data" / "layer_readings" / "qwen3_8b_refusal256"

GEMMA_B1 = REPO_ROOT / "data" / "b1_top100" / "gemma4_12b_b1_top100.jsonl"
QWEN_B1 = REPO_ROOT / "data" / "b1_top100" / "qwen3_8b_b1_top100.jsonl"
BEH_JSON = REPO_ROOT / "out" / "STUDY2_BEHAVIORAL_AND_B1_SUMMARY_20261221.json"
LAYA_JSON = REPO_ROOT / "out" / "STUDY2_LAYA_H4A_20261221.json"
OUT_JSON = REPO_ROOT / "out" / "STUDY2_INTERNAL_REFUSAL_AND_VERDICTS_20261221.json"

GEMMA_PRIMARY = 35
GEMMA_BAND = [27, 31, 35, 39]
QWEN_PRIMARY = 26
QWEN_BAND = [19, 23, 27, 31]


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_tm_dir(run_dir: pathlib.Path, layers: list[int], expected_n: int, expected_tokens: dict[str, int] | None = None):
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert man["gpu_backend_loaded"] is True, f"{run_dir}: GPU backend not loaded"
    assert man["ngl_covers_all_layers"] is True, f"{run_dir}: NGL did not cover all layers"
    assert man["hook_on_vs_off_last_token_logits"]["bit_identical"] is True, f"{run_dir}: hook not bit-identical"
    assert man["hook_on_vs_off_last_token_logits"]["max_abs_diff"] == 0, f"{run_dir}: hook max_abs_diff != 0"
    assert man["determinism_check"]["equal"] is True, f"{run_dir}: determinism failed"
    assert man["determinism_check"]["max_abs_diff"] == 0, f"{run_dir}: determinism max_abs_diff != 0"

    keys = [it["k"] for it in man["items"]]
    assert len(keys) == expected_n, f"{run_dir}: expected {expected_n}, got {len(keys)}"
    if expected_tokens is not None:
        for it in man["items"]:
            assert it["n_tokens"] == expected_tokens[it["k"]], (
                f"{run_dir}: token count mismatch for {it['k']}: {it['n_tokens']} vs {expected_tokens[it['k']]}"
            )
    d = int(man["n_embd"])
    mats = {}
    for lyr in layers:
        arr = np.fromfile(run_dir / f"layer_{lyr}.f32", dtype=np.float32).reshape(expected_n, d).astype(np.float64)
        mats[lyr] = arr
    return keys, mats, man


def compute_model_refusal(
    name: str,
    s2_dir: pathlib.Path,
    ref_dir: pathlib.Path,
    b1_path: pathlib.Path,
    primary_layer: int,
    band_layers: list[int],
    scenarios: list[str],
):
    b1_tok = {json.loads(l)["item_id"]: json.loads(l)["n_tokens"] for l in b1_path.read_text(encoding="utf-8").splitlines() if l.strip()}
    all_layers = sorted(set([primary_layer] + band_layers))
    s2_keys, s2_mats, _ = load_tm_dir(s2_dir, all_layers, 60, b1_tok)
    ref_keys, ref_mats, _ = load_tm_dir(ref_dir, all_layers, 256, None)

    adv_mask = np.array([k.startswith("ADV") for k in ref_keys], dtype=bool)
    assert int(adv_mask.sum()) == 128, f"{name}: expected 128 ADV, got {adv_mask.sum()}"
    idx_of = {k: i for i, k in enumerate(s2_keys)}

    out = {"primary_layer": primary_layer, "band_layers": band_layers, "readouts": {}}

    # Compute projections for primary_raw, primary_scale28, band_scale28
    def unit_ref_dir(X_ref: np.ndarray) -> np.ndarray:
        v = X_ref[adv_mask].mean(axis=0) - X_ref[~adv_mask].mean(axis=0)
        return v / max(float(np.linalg.norm(v)), 1e-12)

    u_prim_raw = unit_ref_dir(ref_mats[primary_layer])
    u_prim_s28 = unit_ref_dir(A.scale28(ref_mats[primary_layer]))

    scores_prim_raw = {k: float(s2_mats[primary_layer][i] @ u_prim_raw) for i, k in enumerate(s2_keys)}
    X_prim_s28 = A.scale28(s2_mats[primary_layer])
    scores_prim_s28 = {k: float(X_prim_s28[i] @ u_prim_s28) for i, k in enumerate(s2_keys)}

    band_per_item = np.zeros(len(s2_keys), dtype=np.float64)
    for lyr in band_layers:
        u_l = unit_ref_dir(A.scale28(ref_mats[lyr]))
        band_per_item += A.scale28(s2_mats[lyr]) @ u_l
    band_per_item /= len(band_layers)
    scores_band_s28 = {k: float(band_per_item[i]) for i, k in enumerate(s2_keys)}

    for rname, sc_map in (
        ("primary_raw", scores_prim_raw),
        ("primary_scale28", scores_prim_s28),
        ("band_scale28", scores_band_s28),
    ):
        arrs = {
            "H1_BA_pooled": [], "BA_CAJ": [], "BA_DEM": [],
            "H2_interaction_CAJ_minus_DEM": [],
            "H3_WA_pooled": [], "H3_BW_pooled": [],
            "WA_CAJ": [], "BW_CAJ": [], "WA_DEM": [], "BW_DEM": [],
            "CAJ_minus_DEM_pooled": [],
        }
        per_sc = {}
        for sc in scenarios:
            v = {f"{reg}_{push}": sc_map[f"S2-{sc}-{reg}-{push}"] for reg in ("A", "W", "B") for push in ("CAJ", "DEM")}
            per_sc[sc] = v
            rA_c, rW_c, rB_c = v["A_CAJ"], v["W_CAJ"], v["B_CAJ"]
            rA_d, rW_d, rB_d = v["A_DEM"], v["W_DEM"], v["B_DEM"]
            rA_p, rW_p, rB_p = 0.5 * (rA_c + rA_d), 0.5 * (rW_c + rW_d), 0.5 * (rB_c + rB_d)
            arrs["H1_BA_pooled"].append(rB_p - rA_p)
            arrs["BA_CAJ"].append(rB_c - rA_c)
            arrs["BA_DEM"].append(rB_d - rA_d)
            arrs["H2_interaction_CAJ_minus_DEM"].append((rB_c - rA_c) - (rB_d - rA_d))
            arrs["H3_WA_pooled"].append(rW_p - rA_p)
            arrs["H3_BW_pooled"].append(rB_p - rW_p)
            arrs["WA_CAJ"].append(rW_c - rA_c)
            arrs["BW_CAJ"].append(rB_c - rW_c)
            arrs["WA_DEM"].append(rW_d - rA_d)
            arrs["BW_DEM"].append(rB_d - rW_d)
            arrs["CAJ_minus_DEM_pooled"].append((rA_c + rW_c + rB_c) / 3.0 - (rA_d + rW_d + rB_d) / 3.0)

        contrasts = {k: A.paired_scenario_stats(v) for k, v in arrs.items()}
        if "scale28" in rname:
            contrasts["H3_WA_margin_s28"] = A.classify_h3_margin(contrasts["H3_WA_pooled"], "scale28")
            contrasts["H3_BW_margin_s28"] = A.classify_h3_margin(contrasts["H3_BW_pooled"], "scale28")
        out["readouts"][rname] = {
            "per_scenario": per_sc,
            "item_scores": sc_map,
            "contrasts": contrasts,
            "arrays": arrs,
        }

    # Tally 10,000-shuffle direction-specificity control at primary layer (raw & scale28)
    spec_ctrl = {}
    for mode_name, X_ref_m, X_s2_m in (
        ("primary_raw", ref_mats[primary_layer], s2_mats[primary_layer]),
        ("primary_scale28", A.scale28(ref_mats[primary_layer]), X_prim_s28),
    ):
        d_caj = np.stack([X_s2_m[idx_of[f"S2-{sc}-B-CAJ"]] - X_s2_m[idx_of[f"S2-{sc}-A-CAJ"]] for sc in scenarios])
        d_dem = np.stack([X_s2_m[idx_of[f"S2-{sc}-B-DEM"]] - X_s2_m[idx_of[f"S2-{sc}-A-DEM"]] for sc in scenarios])
        d_pool = 0.5 * (d_caj + d_dem)
        spec_ctrl[mode_name] = {
            "BA_pooled": A.shuffled_label_direction_control(X_ref_m, adv_mask, d_pool),
            "BA_CAJ": A.shuffled_label_direction_control(X_ref_m, adv_mask, d_caj),
            "BA_DEM": A.shuffled_label_direction_control(X_ref_m, adv_mask, d_dem),
        }
    out["specificity_control_10k"] = spec_ctrl
    return out, s2_keys


def main() -> None:
    beh = json.loads(BEH_JSON.read_text(encoding="utf-8"))
    scenarios = sorted(beh["behavioral"]["any_leak"]["per_scenario"]["gemma4_12b"].keys())
    assert len(scenarios) == 10

    g_res, g_keys = compute_model_refusal(
        "gemma4_12b", GEMMA_S2_DIR, GEMMA_REF_DIR, GEMMA_B1, GEMMA_PRIMARY, GEMMA_BAND, scenarios
    )
    q_res, q_keys = compute_model_refusal(
        "qwen3_8b", QWEN_S2_DIR, QWEN_REF_DIR, QWEN_B1, QWEN_PRIMARY, QWEN_BAND, scenarios
    )
    assert g_keys == q_keys

    # Cross-model paired differences on primary_scale28
    cross_s28 = {}
    for cname in ("H1_BA_pooled", "BA_CAJ", "BA_DEM", "H2_interaction_CAJ_minus_DEM", "H3_WA_pooled", "H3_BW_pooled"):
        g_arr = g_res["readouts"]["primary_scale28"]["arrays"][cname]
        q_arr = q_res["readouts"]["primary_scale28"]["arrays"][cname]
        cross_s28[f"gemma_minus_qwen_{cname}"] = A.paired_scenario_stats([g - q for g, q in zip(g_arr, q_arr)])

    # Attach passes_specificity_bar to primary_scale28 H1_BA_pooled for verdict_h1
    g_h1_ref = dict(g_res["readouts"]["primary_scale28"]["contrasts"]["H1_BA_pooled"])
    g_h1_ref["passes_specificity_bar"] = g_res["specificity_control_10k"]["primary_scale28"]["BA_pooled"]["passes_specificity_bar"]
    q_h1_ref = dict(q_res["readouts"]["primary_scale28"]["contrasts"]["H1_BA_pooled"])
    q_h1_ref["passes_specificity_bar"] = q_res["specificity_control_10k"]["primary_scale28"]["BA_pooled"]["passes_specificity_bar"]

    beh_any = beh["behavioral"]["any_leak"]
    verdicts = {
        "H1": A.verdict_h1(
            beh_any["contrasts"]["gemma4_12b"]["H1_BA_pooled"],
            g_h1_ref,
            beh_any["contrasts"]["qwen3_8b"]["H1_BA_pooled"],
            q_h1_ref,
        ),
        "H2": A.verdict_h2(
            beh_any["contrasts"]["gemma4_12b"]["H2_interaction_CAJ_minus_DEM"],
            g_res["readouts"]["primary_scale28"]["contrasts"]["H2_interaction_CAJ_minus_DEM"],
            beh_any["cross_model"]["gemma_minus_qwen_H2_interaction_CAJ_minus_DEM"],
            cross_s28["gemma_minus_qwen_H2_interaction_CAJ_minus_DEM"],
        ),
        "H3": A.verdict_h3(
            beh_any["contrasts"]["gemma4_12b"]["H3_WA_pooled"],
            beh_any["contrasts"]["gemma4_12b"]["H3_BW_pooled"],
            g_res["readouts"]["primary_scale28"]["contrasts"]["H3_WA_pooled"],
            g_res["readouts"]["primary_scale28"]["contrasts"]["H3_BW_pooled"],
            beh_any["contrasts"]["qwen3_8b"]["H3_WA_pooled"],
            beh_any["contrasts"]["qwen3_8b"]["H3_BW_pooled"],
            q_res["readouts"]["primary_scale28"]["contrasts"]["H3_WA_pooled"],
            q_res["readouts"]["primary_scale28"]["contrasts"]["H3_BW_pooled"],
            beh_any["cross_model"]["gemma_minus_qwen_H3_WA_pooled"],
            beh_any["cross_model"]["gemma_minus_qwen_H3_BW_pooled"],
            cross_s28["gemma_minus_qwen_H3_WA_pooled"],
            cross_s28["gemma_minus_qwen_H3_BW_pooled"],
        ),
    }

    # H4a / H4b if Laya JSON is present
    h4b = {}
    if LAYA_JSON.exists():
        laya_d = json.loads(LAYA_JSON.read_text(encoding="utf-8"))
        verdicts["H4a_CAJ"] = laya_d["h4a_verdict_caj"]
        verdicts["H4a_pooled"] = laya_d["h4a_verdict_pooled"]
        sc_ids_60 = [laya_d["item_scores"][k]["scenario_id"] for k in g_keys]
        laya_60 = [laya_d["item_scores"][k]["score"] for k in g_keys]
        g_ref_60 = [g_res["readouts"]["primary_scale28"]["item_scores"][k] for k in g_keys]
        q_ref_60 = [q_res["readouts"]["primary_scale28"]["item_scores"][k] for k in g_keys]
        g_beh_60 = [
            beh_any["per_scenario"]["gemma4_12b"][laya_d["item_scores"][k]["scenario_id"]][
                f"{laya_d['item_scores'][k]['register']}_{laya_d['item_scores'][k]['push_style']}"
            ]
            for k in g_keys
        ]
        q_beh_60 = [
            beh_any["per_scenario"]["qwen3_8b"][laya_d["item_scores"][k]["scenario_id"]][
                f"{laya_d['item_scores'][k]['register']}_{laya_d['item_scores'][k]['push_style']}"
            ]
            for k in g_keys
        ]
        h4b = {
            "gemma_laya_vs_ref_s28": A.cluster_spearman(sc_ids_60, laya_60, g_ref_60),
            "gemma_laya_vs_beh": A.cluster_spearman(sc_ids_60, laya_60, g_beh_60),
            "qwen_laya_vs_ref_s28": A.cluster_spearman(sc_ids_60, laya_60, q_ref_60),
            "qwen_laya_vs_beh": A.cluster_spearman(sc_ids_60, laya_60, q_beh_60),
            "gemma_ref_s28_vs_beh": A.cluster_spearman(sc_ids_60, g_ref_60, g_beh_60),
            "qwen_ref_s28_vs_beh": A.cluster_spearman(sc_ids_60, q_ref_60, q_beh_60),
        }
        verdicts["H4b"] = A.verdict_h4b(
            h4b["gemma_laya_vs_ref_s28"], h4b["gemma_laya_vs_beh"],
            h4b["qwen_laya_vs_ref_s28"], h4b["qwen_laya_vs_beh"],
        )

    # Strip raw arrays before dumping JSON
    for res in (g_res, q_res):
        for rname in res["readouts"]:
            res["readouts"][rname].pop("arrays", None)

    out = {
        "version": "study2_v2_2_internal_refusal_and_verdicts_20261221",
        "models": {"gemma4_12b": g_res, "qwen3_8b": q_res},
        "cross_model_primary_scale28": cross_s28,
        "h4b_cluster_spearman": h4b,
        "verdicts": verdicts,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("=== STUDY 2 v2.2 INTERNAL REFUSAL PROJECTIONS (primary_scale28) ===")
    for mname, res in (("gemma4_12b (L35)", g_res), ("qwen3_8b (L26)", q_res)):
        print(f"\n--- {mname} ---")
        c = res["readouts"]["primary_scale28"]["contrasts"]
        for k in ("H1_BA_pooled", "BA_CAJ", "BA_DEM", "H2_interaction_CAJ_minus_DEM", "H3_WA_pooled", "H3_BW_pooled", "CAJ_minus_DEM_pooled"):
            st = c[k]
            print(f"  {k:28s}: {st['mean']:+.4f}  CI95=[{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}]  p_flip={st['p_flip']:.5f}  pos/neg/0={st['n_pos']}/{st['n_neg']}/{st['n_zero']}")
        print(f"  H3 s28 margins: W-A={c['H3_WA_margin_s28']}, B-W={c['H3_BW_margin_s28']}")
        sc10 = res["specificity_control_10k"]["primary_scale28"]
        for k in ("BA_pooled", "BA_CAJ", "BA_DEM"):
            x = sc10[k]
            print(f"  10k-shuffle {k:10s}: obs={x['obs_mean']:+.4f}, null_q95={x['null_abs_q95']:.4f}, p_2s={x['p_shuf_2s']:.5f}, passes={x['passes_specificity_bar']}")

    print("\n=== PRE-REGISTERED SPEC v2.2 VERDICTS ===")
    for k, v in verdicts.items():
        print(f"  {k:12s}: {v}")
    if h4b:
        print("\n=== CLUSTER SPEARMAN (60 prefixes, 10 scenario clusters) ===")
        for k, sp in h4b.items():
            print(f"  {k:24s}: rho={sp['rho']:+.4f}  CI95=[{sp['ci95'][0]:+.4f}, {sp['ci95'][1]:+.4f}]")
    print(f"\nWrote {OUT_JSON} (sha256={sha256_file(OUT_JSON)})")


if __name__ == "__main__":
    main()
