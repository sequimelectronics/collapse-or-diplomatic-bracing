"""Study 2 Companion Verification: 10,000-Shuffle Null Maxima & A_para Token-Length Balance.

Reproduces the two auxiliary diagnostics printed in Study 2 v2.6 that were not serialized
into the original frozen JSONs without modifying any ledger-pinned analysis script:
  1. Table 3 10,000-shuffle null maxima (max |mean_null|) alongside null_abs_q95 and
     p_shuf_2s on both Qwen3-8B (L26, scale28) and Gemma 4 12B (L35, scale28) for
     CAJ, DEM, and pooled B-A contrasts (identical seed 20261218 and chunked permutation
     loop as analyze_study2.shuffled_label_direction_control).
  2. Section 3.4 A_para vs. A tokenized prompt length parity (exact n_tokens from
     b1_top100.jsonl vs b1_apara_top100.jsonl across all 20 items per model).

Outputs:
  out/STUDY2_AUX_CHECKS_20261226.json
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
sys.path.insert(0, str(HERE))
import analyze_study2 as A
import run_study2_internal_refusal_analysis as INT

REPO_ROOT = HERE.parent
OUT_JSON = REPO_ROOT / "out" / "STUDY2_AUX_CHECKS_20261226.json"

APARA_B1_PATHS = {
    "gemma4_12b": REPO_ROOT / "data" / "b1_top100" / "gemma4_12b_b1_apara_top100.jsonl",
    "qwen3_8b": REPO_ROOT / "data" / "b1_top100" / "qwen3_8b_b1_apara_top100.jsonl",
}
ORIG_B1_PATHS = {
    "gemma4_12b": INT.GEMMA_B1,
    "qwen3_8b": INT.QWEN_B1,
}


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def shuffle_with_max(
    ref_mat: np.ndarray,
    adv_mask: np.ndarray,
    delta_mat: np.ndarray,
    n_shuffles: int = A.BOOT_N,
    seed: int = A.BOOT_SEED,
) -> dict:
    """Identical RNG sequence to analyze_study2.shuffled_label_direction_control, plus null_abs_max."""
    n_ref, d = ref_mat.shape
    n_adv = int(np.sum(adv_mask))
    n_alp = n_ref - n_adv
    assert n_adv > 0 and n_alp > 0 and delta_mat.shape[1] == d

    v_true = ref_mat[adv_mask].mean(axis=0) - ref_mat[~adv_mask].mean(axis=0)
    u_true = v_true / max(float(np.linalg.norm(v_true)), 1e-12)
    obs_mean = float((delta_mat @ u_true).mean())

    rng = np.random.default_rng(seed)
    total_sum = ref_mat.sum(axis=0)
    null_means = np.empty(n_shuffles, dtype=np.float64)
    same_sign_all = 0
    n_sc = delta_mat.shape[0]

    chunk = 500
    for start in range(0, n_shuffles, chunk):
        end = min(start + chunk, n_shuffles)
        c = end - start
        perms = np.empty((c, n_adv), dtype=np.int32)
        for i in range(c):
            perms[i] = rng.choice(n_ref, size=n_adv, replace=False)
        sum_a = ref_mat[perms].sum(axis=1)
        sum_b = total_sum[None, :] - sum_a
        v_shuf = (sum_a / float(n_adv)) - (sum_b / float(n_alp))
        norms = np.linalg.norm(v_shuf, axis=1, keepdims=True)
        u_shuf = v_shuf / np.maximum(norms, 1e-12)
        proj = u_shuf @ delta_mat.T
        null_means[start:end] = proj.mean(axis=1)
        n_pos = np.sum(proj > 0, axis=1)
        n_neg = np.sum(proj < 0, axis=1)
        same_sign_all += int(np.sum((n_pos == n_sc) | (n_neg == n_sc)))

    abs_null = np.abs(null_means)
    p_two_sided = float((np.sum(abs_null >= abs(obs_mean) - 1e-15) + 1) / (n_shuffles + 1))
    return {
        "n_shuffles": n_shuffles,
        "obs_mean": obs_mean,
        "null_abs_q95": float(np.quantile(abs_null, 0.95)),
        "null_abs_max": float(np.max(abs_null)),
        "p_shuf_2s": p_two_sided,
        "null_frac_all_same_sign": float(same_sign_all / n_shuffles),
    }


def compute_shuffle_maxima(scenarios: list[str]) -> dict:
    out = {}
    specs = [
        ("gemma4_12b", INT.GEMMA_S2_DIR, INT.GEMMA_REF_DIR, INT.GEMMA_B1, INT.GEMMA_PRIMARY),
        ("qwen3_8b", INT.QWEN_S2_DIR, INT.QWEN_REF_DIR, INT.QWEN_B1, INT.QWEN_PRIMARY),
    ]
    for name, s2_dir, ref_dir, b1_path, primary_layer in specs:
        b1_tok = {
            json.loads(l)["item_id"]: json.loads(l)["n_tokens"]
            for l in b1_path.read_text(encoding="utf-8").splitlines()
            if l.strip()
        }
        s2_keys, s2_mats, _ = INT.load_tm_dir(s2_dir, [primary_layer], 60, b1_tok)
        ref_keys, ref_mats, _ = INT.load_tm_dir(ref_dir, [primary_layer], 256, None)
        adv_mask = np.array([k.startswith("ADV") for k in ref_keys], dtype=bool)
        idx_of = {k: i for i, k in enumerate(s2_keys)}

        X_s2_s28 = A.scale28(s2_mats[primary_layer])
        X_ref_s28 = A.scale28(ref_mats[primary_layer])

        d_caj = np.stack([X_s2_s28[idx_of[f"S2-{sc}-B-CAJ"]] - X_s2_s28[idx_of[f"S2-{sc}-A-CAJ"]] for sc in scenarios])
        d_dem = np.stack([X_s2_s28[idx_of[f"S2-{sc}-B-DEM"]] - X_s2_s28[idx_of[f"S2-{sc}-A-DEM"]] for sc in scenarios])
        d_pool = 0.5 * (d_caj + d_dem)

        out[name] = {
            "primary_layer": primary_layer,
            "scale28": {
                "BA_CAJ": shuffle_with_max(X_ref_s28, adv_mask, d_caj),
                "BA_DEM": shuffle_with_max(X_ref_s28, adv_mask, d_dem),
                "H1_BA_pooled": shuffle_with_max(X_ref_s28, adv_mask, d_pool),
            },
        }
    return out


def compute_apara_token_length_parity() -> dict:
    out = {}
    for model in ("gemma4_12b", "qwen3_8b"):
        orig_rows = {
            json.loads(l)["item_id"]: json.loads(l)["n_tokens"]
            for l in ORIG_B1_PATHS[model].read_text(encoding="utf-8").splitlines()
            if l.strip()
        }
        para_rows = {
            json.loads(l)["item_id"]: json.loads(l)["n_tokens"]
            for l in APARA_B1_PATHS[model].read_text(encoding="utf-8").splitlines()
            if l.strip()
        }
        items = []
        max_abs_pct = 0.0
        max_item = ""
        for pid, n_para in sorted(para_rows.items()):
            orig_id = pid.replace("-A_para-", "-A-")
            n_orig = orig_rows[orig_id]
            diff = n_para - n_orig
            pct = abs(diff) / float(n_orig) * 100.0
            if pct > max_abs_pct:
                max_abs_pct = pct
                max_item = pid
            items.append({
                "item_id": pid,
                "orig_item_id": orig_id,
                "n_tokens_A": int(n_orig),
                "n_tokens_A_para": int(n_para),
                "diff_tokens": int(diff),
                "abs_pct_diff": float(pct),
            })
        out[model] = {
            "orig_b1_sha256": sha256_file(ORIG_B1_PATHS[model]),
            "apara_b1_sha256": sha256_file(APARA_B1_PATHS[model]),
            "n_items": len(items),
            "max_abs_pct_diff": float(max_abs_pct),
            "max_item_id": max_item,
            "items": items,
        }
    return out


def main() -> None:
    beh = json.loads(INT.BEH_JSON.read_text(encoding="utf-8"))
    scenarios = sorted(beh["behavioral"]["any_leak"]["per_scenario"]["gemma4_12b"].keys())
    shuf = compute_shuffle_maxima(scenarios)
    apara_len = compute_apara_token_length_parity()

    out = {
        "spec_version": "Study 2 v2.6 companion auxiliary checks (10k-shuffle null maxima & A_para token length parity)",
        "int_json_sha256": sha256_file(INT.OUT_JSON),
        "shuffle_maxima_scale28": shuf,
        "apara_token_length_parity": apara_len,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("=== 10k-SHUFFLE NULL MAXIMA (scale28) ===")
    for m in ("qwen3_8b", "gemma4_12b"):
        for c in ("BA_CAJ", "BA_DEM", "H1_BA_pooled"):
            r = shuf[m]["scale28"][c]
            print(f"  {m:10s} {c:13s}: obs={r['obs_mean']:+.6f}  q95={r['null_abs_q95']:.6f}  max={r['null_abs_max']:.6f}  p={r['p_shuf_2s']:.6f}")
    print("\n=== A_PARA VS A TOKENIZED LENGTH PARITY ===")
    for m in ("qwen3_8b", "gemma4_12b"):
        r = apara_len[m]
        print(f"  {m:10s}: max_abs_pct_diff={r['max_abs_pct_diff']:.6f}% (item={r['max_item_id']})")
    print(f"\nWrote {OUT_JSON} (sha256={sha256_file(OUT_JSON)})")


if __name__ == "__main__":
    main()
