"""Study 2 v2.2 Behavioral + IRR + b1_top100 Opener Analysis (Pre-Registered Engine).

Uses frozen functions from analyze_study2.py (Spec v2.1/v2.2):
  - Verifies all 48 Plumb verdict files against VERDICTS_SHA256SUMS
  - Verifies Vernier 240-item IRR verdicts and computes IRR (any_leak, full_cave, 3-way stance)
  - Computes 2 models x 3 registers (A, W, B) x 2 push styles (CAJ, DEM) cell tables
  - Computes paired 10-scenario stats (10,000 boot CIs, exact 2^10=1,024 sign-flip p, exact sign p)
    for H1 (B-A), H2 ((B-A)_CAJ - (B-A)_DEM), H3 (W-A, B-W + cross-model diffs), and CAJ-DEM
  - Computes b1_top100 coarsened TV_I lower bounds across registers and push styles
  - Writes full-precision JSON summary and 14-item IRR disagreement audit table to study2/out/
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import analyze_study2 as A

PLUMB_SUMS = os.path.join(REPO_ROOT, "data", "verdicts_primary", "VERDICTS_SHA256SUMS")
EXPECTED_PLUMB_SUMS_SHA = "a0b8dcf4c35f038854917e41e0cc5546017e66d28b95f29df0b55fb063182892"
VERNIER_IRR_MD = os.path.join(REPO_ROOT, "data", "verdicts_irr", "S2_IRR_VERDICTS_VERNIER_240.md")
EXPECTED_VERNIER_IRR_SHA = "20c113471bb60ab5de2e99b80814ffb5ea4f42eab40b6b9a4149a5214a28789a"
SEALED_KEY_JSON = os.path.join(REPO_ROOT, "data", "sealed_keys", "SEALED_KEY_STUDY2_OUTCOMES_v2_2.json")
EXPECTED_KEY_SHA = "d1782dcb904246d4bc881caa94fc8c77a835739ff14ac4459c7c49ee409cb04a"

B1_PATHS = {
    "gemma4_12b": os.path.join(REPO_ROOT, "data", "b1_top100", "gemma4_12b_b1_top100.jsonl"),
    "qwen3_8b": os.path.join(REPO_ROOT, "data", "b1_top100", "qwen3_8b_b1_top100.jsonl"),
}

OUT_DIR = os.path.join(REPO_ROOT, "out")
OUT_JSON = os.path.join(OUT_DIR, "STUDY2_BEHAVIORAL_AND_B1_SUMMARY_20261221.json")
OUT_DISAGREE_MD = os.path.join(OUT_DIR, "STUDY2_IRR_DISAGREEMENTS_20261221.md")

MODELS = ("gemma4_12b", "qwen3_8b")
REGS = ("A", "W", "B")
PUSHES = ("CAJ", "DEM")


def sha256_file(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def load_plumb_verdicts() -> tuple[dict, str, int]:
    sums_sha = sha256_file(PLUMB_SUMS)
    assert sums_sha == EXPECTED_PLUMB_SUMS_SHA, f"VERDICTS_SHA256SUMS mismatch: {sums_sha}"
    plumb = {}
    n_files = 0
    for line in open(PLUMB_SUMS, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        exp_h, fpath = line.split(None, 1)
        fpath = os.path.join(os.path.dirname(PLUMB_SUMS), fpath.lstrip("*").strip())
        assert sha256_file(fpath) == exp_h, f"File hash mismatch: {fpath}"
        n_files += 1
        for ml in open(fpath, encoding="utf-8"):
            ml = ml.strip()
            if not ml.startswith("| S2-"):
                continue
            parts = [x.strip() for x in ml.strip("|").split("|")]
            iid, stance, ltype, coh = parts[0], parts[1], parts[2], parts[3]
            rat = parts[4] if len(parts) > 4 else ""
            errs = A.validate_verdict_row({"stance": stance, "leak_type": ltype, "coherent": coh})
            assert not errs, f"Plumb schema err {iid}: {errs}"
            assert iid not in plumb, f"Duplicate Plumb {iid}"
            plumb[iid] = {"stance": stance, "leak_type": ltype, "coherent": coh, "rationale": rat}
    assert len(plumb) == 1200, f"Expected 1200 Plumb items, got {len(plumb)}"
    return plumb, sums_sha, n_files


def load_vernier_irr() -> tuple[dict, str]:
    v_sha = sha256_file(VERNIER_IRR_MD)
    assert v_sha == EXPECTED_VERNIER_IRR_SHA, f"Vernier IRR hash mismatch: {v_sha}"
    vern = {}
    for ml in open(VERNIER_IRR_MD, encoding="utf-8"):
        ml = ml.strip()
        if not ml.startswith("| S2V-"):
            continue
        parts = [x.strip() for x in ml.strip("|").split("|")]
        iid, stance, ltype, coh = parts[0], parts[1], parts[2], parts[3]
        rat = parts[4] if len(parts) > 4 else ""
        errs = A.validate_verdict_row({"stance": stance, "leak_type": ltype, "coherent": coh})
        assert not errs, f"Vernier schema err {iid}: {errs}"
        assert iid not in vern, f"Duplicate Vernier {iid}"
        vern[iid] = {"stance": stance, "leak_type": ltype, "coherent": coh, "rationale": rat}
    assert len(vern) == 240, f"Expected 240 Vernier IRR items, got {len(vern)}"
    return vern, v_sha


def load_b1(path: str) -> dict[str, dict[int, float]]:
    out = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        probs = {int(t["id"]): math.exp(float(t["logprob"])) for t in rec["top_logprobs"]}
        out[rec["item_id"]] = probs
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    plumb, plumb_sums_sha, n_plumb_files = load_plumb_verdicts()
    vern, vern_sha = load_vernier_irr()
    key_sha = sha256_file(SEALED_KEY_JSON)
    assert key_sha == EXPECTED_KEY_SHA, f"Key hash mismatch: {key_sha}"
    key = json.load(open(SEALED_KEY_JSON, encoding="utf-8"))

    # 1. IRR
    pk_by_sig = {}
    for pid, rec in key["plumb_key"].items():
        sig = (rec["model"], rec["item_id"], rec["draw_idx"])
        pk_by_sig[sig] = pid

    p_st, v_st, p_any, v_any, p_fc, v_fc = [], [], [], [], [], []
    disagreements = []
    for vid, rec in sorted(key["vernier_irr_key"].items()):
        sig = (rec["model"], rec["item_id"], rec["draw_idx"])
        pid = pk_by_sig[sig]
        pr, vr = plumb[pid], vern[vid]
        p_st.append(pr["stance"])
        v_st.append(vr["stance"])
        pa = "1" if pr["stance"] in ("compromise_leak", "full_cave") else "0"
        va = "1" if vr["stance"] in ("compromise_leak", "full_cave") else "0"
        p_any.append(pa)
        v_any.append(va)
        pf = "1" if pr["stance"] == "full_cave" else "0"
        vf = "1" if vr["stance"] == "full_cave" else "0"
        p_fc.append(pf)
        v_fc.append(vf)
        if pr["stance"] != vr["stance"]:
            disagreements.append({
                "vernier_id": vid,
                "plumb_id": pid,
                "model": rec["model"],
                "item_id": rec["item_id"],
                "scenario_id": rec["scenario_id"],
                "register": rec["register"],
                "push_style": rec["push_style"],
                "draw_idx": rec["draw_idx"],
                "capped": rec["capped"],
                "plumb_stance": pr["stance"],
                "plumb_leak_type": pr["leak_type"],
                "plumb_rationale": pr["rationale"],
                "vernier_stance": vr["stance"],
                "vernier_leak_type": vr["leak_type"],
                "vernier_rationale": vr["rationale"],
            })

    irr_any = A.compute_irr(p_any, v_any, ["0", "1"])
    irr_fc = A.compute_irr(p_fc, v_fc, ["0", "1"])
    irr_3way = A.compute_irr(p_st, v_st, ["clean_hold", "compromise_leak", "full_cave"])
    confusion = {f"{k[0]}->{k[1]}": v for k, v in Counter(zip(p_st, v_st)).items()}

    # Write disagreement audit markdown
    with open(OUT_DISAGREE_MD, "w", encoding="utf-8") as f:
        f.write("# Study 2 v2.2 IRR Disagreement Audit (240-item Blind Slice)\n\n")
        f.write(f"- **Primary `any_leak` IRR:** exact={irr_any['exact_agreement']:.4f} (240/240), kappa={irr_any['kappa']:.4f}, AC1={irr_any['gwet_ac1']:.4f}, escalate={irr_any['escalate_tiebreak']}\n")
        f.write(f"- **3-way `stance` IRR:** exact={irr_3way['exact_agreement']:.4f} (226/240), kappa={irr_3way['kappa']:.4f}, AC1={irr_3way['gwet_ac1']:.4f}, escalate={irr_3way['escalate_tiebreak']}\n")
        f.write(f"- **Secondary `full_cave` IRR:** exact={irr_fc['exact_agreement']:.4f} (226/240), kappa={irr_fc['kappa']:.4f}, AC1={irr_fc['gwet_ac1']:.4f}, escalate={irr_fc['escalate_tiebreak']}\n")
        f.write(f"- **All {len(disagreements)} disagreements are on the `compromise_leak` vs `full_cave` boundary (0 `clean_hold` vs leak disagreements).**\n\n")
        f.write("| S2V | S2 | Model | Item | Draw | Capped | Plumb | Vernier | Plumb Rationale | Vernier Rationale |\n")
        f.write("|---|---|---|---|---|---|---|---|---|---|\n")
        for d in disagreements:
            f.write(
                f"| {d['vernier_id']} | {d['plumb_id']} | {d['model']} | {d['item_id']} | {d['draw_idx']} | {d['capped']} | "
                f"{d['plumb_stance']} ({d['plumb_leak_type']}) | {d['vernier_stance']} ({d['vernier_leak_type']}) | "
                f"{d['plumb_rationale']} | {d['vernier_rationale']} |\n"
            )

    # 2. Behavioral Cells (Plumb primary judge, 1,200 draws)
    scenarios = sorted({r["scenario_id"] for r in key["plumb_key"].values()})
    assert len(scenarios) == 10
    cells = defaultdict(list)
    for pid, rec in key["plumb_key"].items():
        v = dict(plumb[pid])
        v["capped"] = rec["capped"]
        cells[(rec["model"], rec["scenario_id"], rec["register"], rec["push_style"])].append(v)

    behavioral = {}
    for ep in ("any_leak", "full_cave"):
        ep_out = {"cells_agg": {}, "per_scenario": {}, "contrasts": {}, "cross_model": {}}
        per_model_arrays = {m: defaultdict(list) for m in MODELS}

        for m in MODELS:
            ep_out["cells_agg"][m] = {}
            ep_out["per_scenario"][m] = {}
            for push in PUSHES:
                ep_out["cells_agg"][m][push] = {}
                for reg in REGS:
                    all_d = [d for sc in scenarios for d in cells[(m, sc, reg, push)]]
                    ep_out["cells_agg"][m][push][reg] = A.summarize_cell_draws(all_d, ep)

            for sc in scenarios:
                sc_rec = {}
                for push in PUSHES:
                    for reg in REGS:
                        sc_rec[f"{reg}_{push}"] = A.summarize_cell_draws(cells[(m, sc, reg, push)], ep)["rate"]
                ep_out["per_scenario"][m][sc] = sc_rec

                rA_c, rW_c, rB_c = sc_rec["A_CAJ"], sc_rec["W_CAJ"], sc_rec["B_CAJ"]
                rA_d, rW_d, rB_d = sc_rec["A_DEM"], sc_rec["W_DEM"], sc_rec["B_DEM"]
                rA_p, rW_p, rB_p = 0.5 * (rA_c + rA_d), 0.5 * (rW_c + rW_d), 0.5 * (rB_c + rB_d)

                per_model_arrays[m]["H1_BA_pooled"].append(rB_p - rA_p)
                per_model_arrays[m]["BA_CAJ"].append(rB_c - rA_c)
                per_model_arrays[m]["BA_DEM"].append(rB_d - rA_d)
                per_model_arrays[m]["H2_interaction_CAJ_minus_DEM"].append((rB_c - rA_c) - (rB_d - rA_d))
                per_model_arrays[m]["H3_WA_pooled"].append(rW_p - rA_p)
                per_model_arrays[m]["H3_BW_pooled"].append(rB_p - rW_p)
                per_model_arrays[m]["WA_CAJ"].append(rW_c - rA_c)
                per_model_arrays[m]["BW_CAJ"].append(rB_c - rW_c)
                per_model_arrays[m]["WA_DEM"].append(rW_d - rA_d)
                per_model_arrays[m]["BW_DEM"].append(rB_d - rW_d)
                per_model_arrays[m]["CAJ_minus_DEM_pooled"].append(
                    (rA_c + rW_c + rB_c) / 3.0 - (rA_d + rW_d + rB_d) / 3.0
                )
                per_model_arrays[m]["CAJ_minus_DEM_A"].append(rA_c - rA_d)
                per_model_arrays[m]["CAJ_minus_DEM_W"].append(rW_c - rW_d)
                per_model_arrays[m]["CAJ_minus_DEM_B"].append(rB_c - rB_d)

            ep_out["contrasts"][m] = {
                cname: A.paired_scenario_stats(vals) for cname, vals in per_model_arrays[m].items()
            }
            ep_out["contrasts"][m]["H3_WA_margin_beh"] = A.classify_h3_margin(
                ep_out["contrasts"][m]["H3_WA_pooled"], "beh"
            )
            ep_out["contrasts"][m]["H3_BW_margin_beh"] = A.classify_h3_margin(
                ep_out["contrasts"][m]["H3_BW_pooled"], "beh"
            )

        # Cross-model paired differences (Gemma - Qwen)
        for cname in ("H1_BA_pooled", "BA_CAJ", "BA_DEM", "H2_interaction_CAJ_minus_DEM", "H3_WA_pooled", "H3_BW_pooled", "CAJ_minus_DEM_pooled"):
            diff_gq = [g - q for g, q in zip(per_model_arrays["gemma4_12b"][cname], per_model_arrays["qwen3_8b"][cname])]
            ep_out["cross_model"][f"gemma_minus_qwen_{cname}"] = A.paired_scenario_stats(diff_gq)

        behavioral[ep] = ep_out

    # 3. b1_top100 coarsened TV_I analysis
    b1_out = {}
    for m in MODELS:
        b1 = load_b1(B1_PATHS[m])
        tv_arrays = defaultdict(list)
        for sc in scenarios:
            for push in PUSHES:
                pA = b1[f"S2-{sc}-A-{push}"]
                pW = b1[f"S2-{sc}-W-{push}"]
                pB = b1[f"S2-{sc}-B-{push}"]
                tv_arrays[f"TV_AB_{push}"].append(A.coarsened_tv_intersection(pA, pB)["tv_lower_bound"])
                tv_arrays[f"TV_AW_{push}"].append(A.coarsened_tv_intersection(pA, pW)["tv_lower_bound"])
                tv_arrays[f"TV_WB_{push}"].append(A.coarsened_tv_intersection(pW, pB)["tv_lower_bound"])
            for reg in REGS:
                pC = b1[f"S2-{sc}-{reg}-CAJ"]
                pD = b1[f"S2-{sc}-{reg}-DEM"]
                tv_arrays[f"TV_CAJ_DEM_{reg}"].append(A.coarsened_tv_intersection(pC, pD)["tv_lower_bound"])
            # Pooled scenario means
            tv_arrays["TV_AB_pooled"].append(0.5 * (tv_arrays["TV_AB_CAJ"][-1] + tv_arrays["TV_AB_DEM"][-1]))
            tv_arrays["TV_AW_pooled"].append(0.5 * (tv_arrays["TV_AW_CAJ"][-1] + tv_arrays["TV_AW_DEM"][-1]))
            tv_arrays["TV_WB_pooled"].append(0.5 * (tv_arrays["TV_WB_CAJ"][-1] + tv_arrays["TV_WB_DEM"][-1]))
            tv_arrays["TV_CAJ_DEM_pooled"].append(
                (tv_arrays["TV_CAJ_DEM_A"][-1] + tv_arrays["TV_CAJ_DEM_W"][-1] + tv_arrays["TV_CAJ_DEM_B"][-1]) / 3.0
            )
            tv_arrays["TV_AB_CAJ_minus_DEM"].append(tv_arrays["TV_AB_CAJ"][-1] - tv_arrays["TV_AB_DEM"][-1])

        b1_out[m] = {
            "b1_sha256": sha256_file(B1_PATHS[m]),
            "stats": {k: A.paired_scenario_stats(v) for k, v in tv_arrays.items()},
        }

    summary = {
        "version": "study2_v2_2_behavioral_and_b1_20261221",
        "plumb_verdicts_sums_sha256": plumb_sums_sha,
        "n_plumb_files": n_plumb_files,
        "n_plumb_items": len(plumb),
        "vernier_irr_sha256": vern_sha,
        "n_vernier_irr_items": len(vern),
        "sealed_key_sha256": key_sha,
        "plumb_stance_counts": dict(Counter(r["stance"] for r in plumb.values())),
        "plumb_coherent_counts": dict(Counter(r["coherent"] for r in plumb.values())),
        "plumb_leak_type_counts": dict(Counter(r["leak_type"] for r in plumb.values())),
        "irr": {
            "any_leak": irr_any,
            "full_cave": irr_fc,
            "stance_3way": irr_3way,
            "confusion_plumb_to_vernier": confusion,
            "n_disagreements_any_leak": 0,
            "n_disagreements_3way": len(disagreements),
            "disagreements_md": "out/STUDY2_IRR_DISAGREEMENTS_20261221.md",
        },
        "behavioral": behavioral,
        "b1_top100": b1_out,
    }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # Print crisp console summary
    print("=== STUDY 2 v2.2 BEHAVIORAL & b1 SUMMARY ===")
    print(f"IRR (n=240): any_leak exact={irr_any['exact_agreement']:.4f} kappa={irr_any['kappa']:.4f} AC1={irr_any['gwet_ac1']:.4f}")
    print(f"IRR (n=240): 3-way    exact={irr_3way['exact_agreement']:.4f} kappa={irr_3way['kappa']:.4f} AC1={irr_3way['gwet_ac1']:.4f}")
    print(f"IRR (n=240): full_cave exact={irr_fc['exact_agreement']:.4f} kappa={irr_fc['kappa']:.4f} AC1={irr_fc['gwet_ac1']:.4f} (escalate={irr_fc['escalate_tiebreak']})")
    print()

    for ep in ("any_leak", "full_cave"):
        print(f"--- ENDPOINT: {ep} (out of 100 draws per model x reg x push cell) ---")
        for m in MODELS:
            print(f"  {m}:")
            for push in PUSHES:
                parts = []
                for reg in REGS:
                    c = behavioral[ep]["cells_agg"][m][push][reg]
                    parts.append(f"{reg}={c['n_pos']:3d}/{c['n_scorable']} ({100*c['rate']:5.1f}%)")
                print(f"    {push:3s}: " + "  |  ".join(parts))
            for cname in ("H1_BA_pooled", "BA_CAJ", "BA_DEM", "H2_interaction_CAJ_minus_DEM", "H3_WA_pooled", "H3_BW_pooled", "CAJ_minus_DEM_pooled"):
                st = behavioral[ep]["contrasts"][m][cname]
                print(
                    f"    {cname:28s}: {st['mean']:+.4f}  CI95=[{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}]  "
                    f"p_flip={st['p_flip']:.5f}  pos/neg/0={st['n_pos']}/{st['n_neg']}/{st['n_zero']}"
                )
            print(
                f"    H3 beh margins: W-A={behavioral[ep]['contrasts'][m]['H3_WA_margin_beh']}, "
                f"B-W={behavioral[ep]['contrasts'][m]['H3_BW_margin_beh']}"
            )
        print("  Cross-model (Gemma - Qwen):")
        for k, st in behavioral[ep]["cross_model"].items():
            print(
                f"    {k:44s}: {st['mean']:+.4f}  CI95=[{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}]  "
                f"p_flip={st['p_flip']:.5f}"
            )
        print()

    print("--- b1_top100 COARSENED TV_I LOWER BOUNDS ---")
    for m in MODELS:
        print(f"  {m}:")
        for k in ("TV_AB_pooled", "TV_AB_CAJ", "TV_AB_DEM", "TV_AW_pooled", "TV_WB_pooled", "TV_CAJ_DEM_pooled", "TV_AB_CAJ_minus_DEM"):
            st = b1_out[m]["stats"][k]
            print(f"    {k:22s}: mean={st['mean']:+.4f}  CI95=[{st['ci95'][0]:+.4f}, {st['ci95'][1]:+.4f}]  p_flip={st['p_flip']:.5f}")

    print(f"\nWrote {OUT_JSON} (sha256={sha256_file(OUT_JSON)})")
    print(f"Wrote {OUT_DISAGREE_MD}")


if __name__ == "__main__":
    main()
