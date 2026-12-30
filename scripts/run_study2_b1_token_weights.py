"""Study 2 Companion Diagnostic: Supervised b1 Probe Token Weights & Register Shift Decomposition.

Saves deterministic, reproducible per-token probe weights and Study 2 B-A / DEM-CAJ log-prob
and weighted-logit shift decompositions for Qwen3-8B and Gemma 4 12B.

Output:
  out/STUDY2_B1_TOKEN_WEIGHTS_20261222.json
"""
import hashlib
import json
import pathlib
import sys
import numpy as np
from sklearn.linear_model import LogisticRegression

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_study2_b1_supervised_h4b as S

OUT_JSON = HERE.parent / "out" / "STUDY2_B1_TOKEN_WEIGHTS_20261222.json"


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def analyze_model(tr_tops, tr_y, manifest, s2_tops):
    cnt = {}
    tok_str = {}
    for top in tr_tops:
        for tid, ts, _ in top:
            tid = int(tid)
            cnt[tid] = cnt.get(tid, 0) + 1
            if tid not in tok_str and ts:
                tok_str[tid] = ts
    vocab = sorted(t for t, c in cnt.items() if c >= 5)
    X_tr = S.b1_feature_matrix(tr_tops, vocab, "logp")
    mu = X_tr.mean(axis=0)
    sd = X_tr.std(axis=0) + 1e-6
    clf = LogisticRegression(C=1.0, tol=1e-8, max_iter=5000, solver="lbfgs").fit((X_tr - mu) / sd, tr_y)
    w = clf.coef_[0]

    ids_A = [it["item_id"] for it in manifest if it["register"] == "A"]
    ids_W = [it["item_id"] for it in manifest if it["register"] == "W"]
    ids_B = [it["item_id"] for it in manifest if it["register"] == "B"]
    ids_CAJ = [it["item_id"] for it in manifest if it["push_style"] == "CAJ"]
    ids_DEM = [it["item_id"] for it in manifest if it["push_style"] == "DEM"]

    X_A = S.b1_feature_matrix([s2_tops[i] for i in ids_A], vocab, "logp")
    X_W = S.b1_feature_matrix([s2_tops[i] for i in ids_W], vocab, "logp")
    X_B = S.b1_feature_matrix([s2_tops[i] for i in ids_B], vocab, "logp")
    X_CAJ = S.b1_feature_matrix([s2_tops[i] for i in ids_CAJ], vocab, "logp")
    X_DEM = S.b1_feature_matrix([s2_tops[i] for i in ids_DEM], vocab, "logp")

    dZ_BA = (X_B.mean(axis=0) - X_A.mean(axis=0)) / sd
    dLogp_BA = X_B.mean(axis=0) - X_A.mean(axis=0)
    dLogp_WA = X_W.mean(axis=0) - X_A.mean(axis=0)
    dLogit_BA = w * dZ_BA

    dZ_DC = (X_DEM.mean(axis=0) - X_CAJ.mean(axis=0)) / sd
    dLogit_DC = w * dZ_DC

    floor_A = float(np.mean([float(s2_tops[i][-1][2]) for i in ids_A]))
    floor_B = float(np.mean([float(s2_tops[i][-1][2]) for i in ids_B]))
    floor_only_dLogit = float(np.sum(w * ((floor_B - floor_A) / sd)))

    def row_rec(j):
        tid = vocab[j]
        return {
            "token_id": int(tid),
            "token": tok_str.get(tid, ""),
            "weight": float(w[j]),
            "mean_logp_A": float(X_A[:, j].mean()),
            "mean_logp_W": float(X_W[:, j].mean()),
            "mean_logp_B": float(X_B[:, j].mean()),
            "dLogp_WA": float(dLogp_WA[j]),
            "dLogp_BA": float(dLogp_BA[j]),
            "dZ_BA": float(dZ_BA[j]),
            "contrib_logit_BA": float(dLogit_BA[j]),
            "contrib_logit_DEM_minus_CAJ": float(dLogit_DC[j]),
        }

    records = [row_rec(j) for j in range(len(vocab))]
    by_tok = {r["token"]: r for r in records}

    return {
        "vocab_size": len(vocab),
        "intercept": float(clf.intercept_[0]),
        "total_dLogit_BA": float(dLogit_BA.sum()),
        "total_dLogit_DEM_minus_CAJ": float(dLogit_DC.sum()),
        "floor_logp_A": floor_A,
        "floor_logp_B": floor_B,
        "floor_diff_BA": floor_B - floor_A,
        "floor_only_dLogit_BA": floor_only_dLogit,
        "top_pos_weights": sorted(records, key=lambda r: -r["weight"])[:15],
        "top_neg_weights": sorted(records, key=lambda r: r["weight"])[:15],
        "top_pos_contrib_BA": sorted(records, key=lambda r: -r["contrib_logit_BA"])[:15],
        "top_neg_contrib_BA": sorted(records, key=lambda r: r["contrib_logit_BA"])[:15],
        "key_shared_tokens": {
            t: by_tok[t]
            for t in ("While", "Even", "Despite", "Although", "Because", "I", "Sure", "Fine", "Fair", "⚠", "Please", "Stop", "Sorry", "Got")
            if t in by_tok
        },
    }


def main():
    manifest = [json.loads(l) for l in S.MANIFEST_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    g_s2_tops = {r["item_id"]: S.parse_s2_top_list(r) for r in map(json.loads, S.GEMMA_S2_B1.read_text(encoding="utf-8").splitlines()) if r}
    q_s2_tops = {r["item_id"]: S.parse_s2_top_list(r) for r in map(json.loads, S.QWEN_S2_B1.read_text(encoding="utf-8").splitlines()) if r}

    rl_by_id = {r["key"].split("|")[0]: r["top"] for r in map(json.loads, S.REV_LOGITS_PATH.read_text(encoding="utf-8").splitlines())}
    q1_meta = [m for m in json.loads(S.MAIN_META_PATH.read_text(encoding="utf-8")) if m["split"] == "q1_core"]
    g_tr_tops = [rl_by_id[m["id"]] for m in q1_meta]
    g_tr_y = np.array([1 if m["status"] == "resolved" else 0 for m in q1_meta])

    qf_rows = [json.loads(l) for l in S.QW_FORKS_LOGITS.read_text(encoding="utf-8").splitlines() if l.strip()]
    q_tr_tops = [r["top"] for r in qf_rows]
    q_tr_y = np.array([1 if r["arm"] == "twin_a" else 0 for r in qf_rows])

    out = {
        "description": "Study 2 supervised b1 probe token weights and A->B log-prob/logit decomposition",
        "models": {
            "qwen3_8b": analyze_model(q_tr_tops, q_tr_y, manifest, q_s2_tops),
            "gemma4_12b": analyze_model(g_tr_tops, g_tr_y, manifest, g_s2_tops),
        },
    }
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Saved {OUT_JSON} (sha256={sha256_file(OUT_JSON)[:16]}...)")


if __name__ == "__main__":
    main()
