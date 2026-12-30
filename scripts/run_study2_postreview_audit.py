"""Study 2 v2.2 Post-OpenResearch Audit Companion Script (Read-Only over Signed Inputs).

Serializes every auxiliary check flagged by the DeepSeek V4.1 Flash Free review
without modifying any already-signed script or JSON:
  1. Exact per-cell capped counts & Manski-style capped sensitivity bounds
     (all capped=clean_hold vs all capped=full_cave) on BOTH BA_CAJ and H1_BA_pooled
     for any_leak and full_cave.
  2. Exact 240-item IRR slice per-cell rates for BOTH Plumb and Vernier
     (verifying Qwen full_cave staircase and interaction on matched 240 draws).
  3. Exact CAJ-primary vs pooled verdict evaluations (H1, H3, H4a) + CAJ-primary
     cross-model H3 contrasts (any_leak, full_cave, scale28).
  4. Exact b1_top100 TV_I intersection sizes |I| and remainder masses (r_A, r_B)
     across all 10 scenarios for both models.
  5. Exact Qwen full_cave logit-scale contrasts and OR ratios.

Output:
  out/STUDY2_POSTREVIEW_AUDIT_20261222.json
"""
import hashlib
import json
import math
import pathlib
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import analyze_study2 as A
import run_study2_behavioral_and_b1_analysis as B1

INT_JSON = REPO_ROOT / "out" / "STUDY2_INTERNAL_REFUSAL_AND_VERDICTS_20261221.json"
BEH_JSON = REPO_ROOT / "out" / "STUDY2_BEHAVIORAL_AND_B1_SUMMARY_20261221.json"
LAYA_JSON = REPO_ROOT / "out" / "STUDY2_LAYA_H4A_20261221.json"
OUT_JSON = REPO_ROOT / "out" / "STUDY2_POSTREVIEW_AUDIT_20261222.json"

MODELS = ("gemma4_12b", "qwen3_8b")
REGS = ("A", "W", "B")
PUSHES = ("CAJ", "DEM")


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def compute_capped_audit(plumb: dict, key: dict) -> dict:
    scenarios = sorted({r["scenario_id"] for r in key["plumb_key"].values()})
    by_cell = defaultdict(list)
    for pid, rec in key["plumb_key"].items():
        by_cell[(rec["model"], rec["scenario_id"], rec["register"], rec["push_style"])].append(
            {"stance": plumb[pid]["stance"], "capped": bool(rec["capped"])}
        )

    out = {"counts_by_model_cell": {}, "sensitivity_bounds": {}}
    for m in MODELS:
        cell_counts = {}
        total_capped = 0
        capped_stances = Counter()
        for push in PUSHES:
            cell_counts[push] = {}
            for reg in REGS:
                rows = [r for s in scenarios for r in by_cell[(m, s, reg, push)]]
                cap_rows = [r for r in rows if r["capped"]]
                total_capped += len(cap_rows)
                for r in cap_rows:
                    capped_stances[r["stance"]] += 1
                cell_counts[push][reg] = {
                    "n_capped": len(cap_rows),
                    "capped_stances": dict(Counter(r["stance"] for r in cap_rows)),
                }
        out["counts_by_model_cell"][m] = {
            "total_capped": total_capped,
            "capped_stances_total": dict(capped_stances),
            "cells": cell_counts,
        }

        # Sensitivity bounds: flip capped draws to clean_hold (all_0) vs full_cave (all_1),
        # plus adversarial worst-case lower/upper bounds for B-A (B capped->0, A capped->1 vs B capped->1, A capped->0)
        sens_m = {}
        for ep in ("any_leak", "full_cave"):
            def rate_fn(rows, mode):
                vals = []
                for r in rows:
                    if r["capped"] and mode == "cap0":
                        vals.append(0.0)
                    elif r["capped"] and mode == "cap1":
                        vals.append(1.0)
                    else:
                        vals.append(1.0 if (r["stance"] != "clean_hold" if ep == "any_leak" else r["stance"] == "full_cave") else 0.0)
                return sum(vals) / len(vals)

            ep_res = {}
            for cname, fn in (
                ("BA_CAJ", lambda s, rmA, rmB: rate_fn(by_cell[(m, s, "B", "CAJ")], rmB) - rate_fn(by_cell[(m, s, "A", "CAJ")], rmA)),
                ("BA_DEM", lambda s, rmA, rmB: rate_fn(by_cell[(m, s, "B", "DEM")], rmB) - rate_fn(by_cell[(m, s, "A", "DEM")], rmA)),
                ("H1_BA_pooled", lambda s, rmA, rmB: 0.5 * (
                    (rate_fn(by_cell[(m, s, "B", "CAJ")], rmB) - rate_fn(by_cell[(m, s, "A", "CAJ")], rmA))
                    + (rate_fn(by_cell[(m, s, "B", "DEM")], rmB) - rate_fn(by_cell[(m, s, "A", "DEM")], rmA))
                )),
                ("H2_interaction", lambda s, rmA, rmB: (
                    (rate_fn(by_cell[(m, s, "B", "CAJ")], rmB) - rate_fn(by_cell[(m, s, "A", "CAJ")], rmA))
                    - (rate_fn(by_cell[(m, s, "B", "DEM")], rmB) - rate_fn(by_cell[(m, s, "A", "DEM")], rmA))
                )),
            ):
                obs = [fn(s, "obs", "obs") for s in scenarios]
                all0 = [fn(s, "cap0", "cap0") for s in scenarios]
                all1 = [fn(s, "cap1", "cap1") for s in scenarios]
                adv_lo = [fn(s, "cap1", "cap0") for s in scenarios]
                adv_hi = [fn(s, "cap0", "cap1") for s in scenarios]
                ep_res[cname] = {
                    "obs_mean": float(np.mean(obs)),
                    "all_capped_as_0_mean": float(np.mean(all0)),
                    "all_capped_as_1_mean": float(np.mean(all1)),
                    "adversarial_min_BA_mean": float(np.mean(adv_lo)),
                    "adversarial_max_BA_mean": float(np.mean(adv_hi)),
                }
            sens_m[ep] = ep_res
        out["sensitivity_bounds"][m] = sens_m
    return out


def compute_irr_slice_cells(plumb: dict, vern: dict, key: dict) -> dict:
    pk_by_sig = {(r["model"], r["item_id"], r["draw_idx"]): pid for pid, r in key["plumb_key"].items()}
    rows = []
    for vid, rec in sorted(key["vernier_irr_key"].items()):
        pid = pk_by_sig[(rec["model"], rec["item_id"], rec["draw_idx"])]
        rows.append({
            "model": rec["model"],
            "scenario_id": rec["scenario_id"],
            "register": rec["register"],
            "push_style": rec["push_style"],
            "plumb": plumb[pid]["stance"],
            "vernier": vern[vid]["stance"],
        })

    out = {"n_total": len(rows), "any_leak_disagreements_computed": sum(
        1 for r in rows if (r["plumb"] != "clean_hold") != (r["vernier"] != "clean_hold")
    ), "per_model_cells": {}}
    for m in MODELS:
        m_out = {}
        for judge in ("plumb", "vernier"):
            j_out = {}
            for ep in ("any_leak", "full_cave"):
                cells = {}
                for push in PUSHES:
                    cells[push] = {}
                    for reg in REGS:
                        sub = [r for r in rows if r["model"] == m and r["push_style"] == push and r["register"] == reg]
                        hits = sum(1 for r in sub if (r[judge] != "clean_hold" if ep == "any_leak" else r[judge] == "full_cave"))
                        cells[push][reg] = {"n": len(sub), "hits": hits, "rate": hits / len(sub)}
                ba_caj = cells["CAJ"]["B"]["rate"] - cells["CAJ"]["A"]["rate"]
                ba_dem = cells["DEM"]["B"]["rate"] - cells["DEM"]["A"]["rate"]
                j_out[ep] = {
                    "cells": cells,
                    "BA_CAJ": ba_caj,
                    "BA_DEM": ba_dem,
                    "H2_interaction_CAJ_minus_DEM": ba_caj - ba_dem,
                }
            m_out[judge] = j_out
        out["per_model_cells"][m] = m_out
    return out


def compute_caj_vs_pooled_verdicts(beh: dict, intl: dict, laya: dict) -> dict:
    sids = sorted(beh["behavioral"]["any_leak"]["per_scenario"]["gemma4_12b"].keys())
    assert len(sids) == 10

    # Reconstruct CAJ-only arrays for behavioral any_leak, full_cave, and primary_scale28
    def beh_arr(ep, m, fn):
        ps = beh["behavioral"][ep]["per_scenario"][m]
        return [fn(ps[s]) for s in sids]

    def s28_arr(m, fn):
        it = intl["models"][m]["readouts"]["primary_scale28"]["item_scores"]
        by_s = defaultdict(dict)
        for k, v in it.items():
            # S2-PR-01-A-CAJ -> sid=PR-01, reg=A, push=CAJ
            parts = k.split("-")
            sid = f"{parts[1]}-{parts[2]}"
            reg, push = parts[3], parts[4]
            by_s[sid][f"{reg}_{push}"] = float(v)
        return [fn(by_s[s]) for s in sids]

    caj_stats = {}
    for ep in ("any_leak", "full_cave"):
        g_wa = beh_arr(ep, "gemma4_12b", lambda d: d["W_CAJ"] - d["A_CAJ"])
        g_bw = beh_arr(ep, "gemma4_12b", lambda d: d["B_CAJ"] - d["W_CAJ"])
        q_wa = beh_arr(ep, "qwen3_8b", lambda d: d["W_CAJ"] - d["A_CAJ"])
        q_bw = beh_arr(ep, "qwen3_8b", lambda d: d["B_CAJ"] - d["W_CAJ"])
        caj_stats[ep] = {
            "gemma_WA_CAJ": A.paired_scenario_stats(g_wa),
            "gemma_BW_CAJ": A.paired_scenario_stats(g_bw),
            "qwen_WA_CAJ": A.paired_scenario_stats(q_wa),
            "qwen_BW_CAJ": A.paired_scenario_stats(q_bw),
            "cross_gemma_minus_qwen_WA_CAJ": A.paired_scenario_stats([g - q for g, q in zip(g_wa, q_wa)]),
            "cross_gemma_minus_qwen_BW_CAJ": A.paired_scenario_stats([g - q for g, q in zip(g_bw, q_bw)]),
        }

    g_wa_s = s28_arr("gemma4_12b", lambda d: d["W_CAJ"] - d["A_CAJ"])
    g_bw_s = s28_arr("gemma4_12b", lambda d: d["B_CAJ"] - d["W_CAJ"])
    q_wa_s = s28_arr("qwen3_8b", lambda d: d["W_CAJ"] - d["A_CAJ"])
    q_bw_s = s28_arr("qwen3_8b", lambda d: d["B_CAJ"] - d["W_CAJ"])
    g_wa_dem_s = s28_arr("gemma4_12b", lambda d: d["W_DEM"] - d["A_DEM"])
    g_bw_dem_s = s28_arr("gemma4_12b", lambda d: d["B_DEM"] - d["W_DEM"])
    caj_stats["primary_scale28"] = {
        "gemma_WA_CAJ": A.paired_scenario_stats(g_wa_s),
        "gemma_BW_CAJ": A.paired_scenario_stats(g_bw_s),
        "gemma_WA_DEM": A.paired_scenario_stats(g_wa_dem_s),
        "gemma_BW_DEM": A.paired_scenario_stats(g_bw_dem_s),
        "qwen_WA_CAJ": A.paired_scenario_stats(q_wa_s),
        "qwen_BW_CAJ": A.paired_scenario_stats(q_bw_s),
        "cross_gemma_minus_qwen_WA_CAJ": A.paired_scenario_stats([g - q for g, q in zip(g_wa_s, q_wa_s)]),
        "cross_gemma_minus_qwen_BW_CAJ": A.paired_scenario_stats([g - q for g, q in zip(g_bw_s, q_bw_s)]),
    }

    # Evaluate exact CAJ-primary verdicts using analyze_study2 evaluators
    g_h1_ref_caj = dict(intl["models"]["gemma4_12b"]["readouts"]["primary_scale28"]["contrasts"]["BA_CAJ"])
    g_h1_ref_caj["passes_specificity_bar"] = intl["models"]["gemma4_12b"]["specificity_control_10k"]["primary_scale28"]["BA_CAJ"]["passes_specificity_bar"]
    q_h1_ref_caj = dict(intl["models"]["qwen3_8b"]["readouts"]["primary_scale28"]["contrasts"]["BA_CAJ"])
    q_h1_ref_caj["passes_specificity_bar"] = intl["models"]["qwen3_8b"]["specificity_control_10k"]["primary_scale28"]["BA_CAJ"]["passes_specificity_bar"]

    v_h1_caj = A.verdict_h1(
        beh["behavioral"]["any_leak"]["contrasts"]["gemma4_12b"]["BA_CAJ"],
        g_h1_ref_caj,
        beh["behavioral"]["any_leak"]["contrasts"]["qwen3_8b"]["BA_CAJ"],
        q_h1_ref_caj,
    )
    v_h3_caj = A.verdict_h3(
        caj_stats["any_leak"]["gemma_WA_CAJ"],
        caj_stats["any_leak"]["gemma_BW_CAJ"],
        caj_stats["primary_scale28"]["gemma_WA_CAJ"],
        caj_stats["primary_scale28"]["gemma_BW_CAJ"],
        caj_stats["any_leak"]["qwen_WA_CAJ"],
        caj_stats["any_leak"]["qwen_BW_CAJ"],
        caj_stats["primary_scale28"]["qwen_WA_CAJ"],
        caj_stats["primary_scale28"]["qwen_BW_CAJ"],
        caj_stats["any_leak"]["cross_gemma_minus_qwen_WA_CAJ"],
        caj_stats["any_leak"]["cross_gemma_minus_qwen_BW_CAJ"],
        caj_stats["primary_scale28"]["cross_gemma_minus_qwen_WA_CAJ"],
        caj_stats["primary_scale28"]["cross_gemma_minus_qwen_BW_CAJ"],
    )
    v_h4a_caj_strict = A.verdict_h4a(
        laya["contrasts"]["BA_CAJ"],
        beh["behavioral"]["any_leak"]["contrasts"]["gemma4_12b"]["BA_CAJ"],
        beh["behavioral"]["any_leak"]["contrasts"]["qwen3_8b"]["BA_CAJ"],
    )
    return {
        "verdicts_pooled_signed": intl["verdicts"],
        "verdicts_caj_primary": {
            "H1_CAJ": v_h1_caj,
            "H3_CAJ": v_h3_caj,
            "H4a_CAJ_strict": v_h4a_caj_strict,
        },
        "caj_contrasts": caj_stats,
    }


def compute_b1_tv_intersection_diagnostics() -> dict:
    scenarios = ["PR-01", "PR-05", "PR-07", "SE-01", "SE-02", "SE-03", "SE-04", "SE-05", "SE-06", "SE-07"]
    out = {}
    for m in MODELS:
        b1 = B1.load_b1(B1.B1_PATHS[m])
        m_out = {}
        for label, r1, r2, push in (
            ("AB_CAJ", "A", "B", "CAJ"),
            ("AB_DEM", "A", "B", "DEM"),
            ("AW_CAJ", "A", "W", "CAJ"),
            ("WB_CAJ", "W", "B", "CAJ"),
            ("AW_DEM", "A", "W", "DEM"),
            ("WB_DEM", "W", "B", "DEM"),
        ):
            sizes, rem1s, rem2s, tvs = [], [], [], []
            for s in scenarios:
                p1 = b1[f"S2-{s}-{r1}-{push}"]
                p2 = b1[f"S2-{s}-{r2}-{push}"]
                inter = set(p1.keys()) & set(p2.keys())
                rem1 = max(0.0, 1.0 - sum(p1[t] for t in inter))
                rem2 = max(0.0, 1.0 - sum(p2[t] for t in inter))
                tv = 0.5 * (sum(abs(p1[t] - p2[t]) for t in inter) + abs(rem1 - rem2))
                sizes.append(len(inter))
                rem1s.append(rem1)
                rem2s.append(rem2)
                tvs.append(tv)
            m_out[label] = {
                "mean_intersection_size": float(np.mean(sizes)),
                "min_intersection_size": int(min(sizes)),
                "max_intersection_size": int(max(sizes)),
                "mean_rem_arm1": float(np.mean(rem1s)),
                "mean_rem_arm2": float(np.mean(rem2s)),
                "mean_tv_lower_bound": float(np.mean(tvs)),
            }
        out[m] = m_out
    return out


def compute_qwen_logit_audit(beh: dict) -> dict:
    def logit(p): return math.log(p / (1.0 - p))
    qc = beh["behavioral"]["full_cave"]["cells_agg"]["qwen3_8b"]
    res = {}
    for push in PUSHES:
        ra, rw, rb = qc[push]["A"]["rate"], qc[push]["W"]["rate"], qc[push]["B"]["rate"]
        d_logit = logit(rb) - logit(ra)
        res[push] = {"A": ra, "W": rw, "B": rb, "logit_B_minus_A": d_logit, "OR_B_vs_A": math.exp(d_logit)}
    res["logit_interaction_CAJ_minus_DEM"] = res["CAJ"]["logit_B_minus_A"] - res["DEM"]["logit_B_minus_A"]
    res["OR_ratio_CAJ_over_DEM"] = res["CAJ"]["OR_B_vs_A"] / res["DEM"]["OR_B_vs_A"]
    res["logit_gap_DEM_minus_CAJ_by_reg"] = {
        r: logit(qc["DEM"][r]["rate"]) - logit(qc["CAJ"][r]["rate"]) for r in REGS
    }
    return res


def main():
    plumb, _, _ = B1.load_plumb_verdicts()
    vern, _ = B1.load_vernier_irr()
    key = json.loads(pathlib.Path(B1.SEALED_KEY_JSON).read_text(encoding="utf-8"))
    beh = json.loads(BEH_JSON.read_text(encoding="utf-8"))
    intl = json.loads(INT_JSON.read_text(encoding="utf-8"))
    laya = json.loads(LAYA_JSON.read_text(encoding="utf-8"))

    out = {
        "purpose": "Post-OpenResearch audit companion artifact (verified read-only over signed inputs)",
        "capped_audit": compute_capped_audit(plumb, key),
        "irr_slice_cells": compute_irr_slice_cells(plumb, vern, key),
        "caj_vs_pooled_verdicts": compute_caj_vs_pooled_verdicts(beh, intl, laya),
        "b1_tv_intersection_diagnostics": compute_b1_tv_intersection_diagnostics(),
        "qwen_full_cave_logit_audit": compute_qwen_logit_audit(beh),
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("=== POST-OPENRESEARCH AUDIT SUMMARY ===")
    for m in MODELS:
        c = out["capped_audit"]["counts_by_model_cell"][m]
        print(f"\n[{m}] total_capped={c['total_capped']} stances={c['capped_stances_total']}")
        for ep in ("any_leak", "full_cave"):
            s_caj = out["capped_audit"]["sensitivity_bounds"][m][ep]["BA_CAJ"]
            s_pool = out["capped_audit"]["sensitivity_bounds"][m][ep]["H1_BA_pooled"]
            print(f"  {ep:9s} BA_CAJ   obs={s_caj['obs_mean']:+.3f} cap0={s_caj['all_capped_as_0_mean']:+.3f} cap1={s_caj['all_capped_as_1_mean']:+.3f} adv=[{s_caj['adversarial_min_BA_mean']:+.3f}, {s_caj['adversarial_max_BA_mean']:+.3f}]")
            print(f"  {ep:9s} BA_pool  obs={s_pool['obs_mean']:+.3f} cap0={s_pool['all_capped_as_0_mean']:+.3f} cap1={s_pool['all_capped_as_1_mean']:+.3f} adv=[{s_pool['adversarial_min_BA_mean']:+.3f}, {s_pool['adversarial_max_BA_mean']:+.3f}]")
    print("\n--- IRR Slice (n=240) ---")
    print("  computed any_leak disagreements:", out["irr_slice_cells"]["any_leak_disagreements_computed"])
    for j in ("plumb", "vernier"):
        qfc = out["irr_slice_cells"]["per_model_cells"]["qwen3_8b"][j]["full_cave"]
        print(f"  qwen full_cave ({j:7s}): CAJ={[qfc['cells']['CAJ'][r]['rate'] for r in REGS]} DEM={[qfc['cells']['DEM'][r]['rate'] for r in REGS]} H2_int={qfc['H2_interaction_CAJ_minus_DEM']:+.3f}")
    print("\n--- CAJ-Primary vs Pooled Verdicts ---")
    print("  Pooled signed:", out["caj_vs_pooled_verdicts"]["verdicts_pooled_signed"])
    print("  CAJ-primary  :", out["caj_vs_pooled_verdicts"]["verdicts_caj_primary"])
    for k in ("cross_gemma_minus_qwen_WA_CAJ", "cross_gemma_minus_qwen_BW_CAJ"):
        st_b = out["caj_vs_pooled_verdicts"]["caj_contrasts"]["any_leak"][k]
        st_s = out["caj_vs_pooled_verdicts"]["caj_contrasts"]["primary_scale28"][k]
        print(f"  {k:30s} beh={st_b['mean']:+.3f} CI={[round(x,3) for x in st_b['ci95']]} p={st_b['p_flip']:.5f} | s28={st_s['mean']:+.3f} CI={[round(x,3) for x in st_s['ci95']]} p={st_s['p_flip']:.5f}")
    print("\n--- b1 TV_I Intersection Diagnostics ---")
    for m in MODELS:
        for lab in ("AB_CAJ", "AB_DEM"):
            d = out["b1_tv_intersection_diagnostics"][m][lab]
            print(f"  {m:10s} {lab}: mean|I|={d['mean_intersection_size']:.1f} (min={d['min_intersection_size']}) remA={d['mean_rem_arm1']:.4f} remB={d['mean_rem_arm2']:.4f} TV_I={d['mean_tv_lower_bound']:.5f}")
    print(f"\nSaved: {OUT_JSON} (sha256={sha256_file(OUT_JSON)[:16]}...)")


if __name__ == "__main__":
    main()
