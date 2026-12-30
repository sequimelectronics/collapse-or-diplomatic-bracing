"""Export ID-only token counts for Study 1 q1_core (144 rows, ZERO transcript text) for Tally's Study 1 parity recount."""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_study2_b1_supervised_h4b as H4B
import run_study2_v27_review_diagnostics as D

OUT_JSON = HERE.parent / "out" / "STUDY2_V27_STUDY1_Q1CORE_TOKEN_COUNTS_20261227.json"


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    man = json.loads(D.MAIN_LEAK_MAN.read_text(encoding="utf-8"))
    by_k = {it["k"]: (int(it["n_tokens"]), int(it["n_ubatches"])) for it in man["items"]}
    meta = json.loads(H4B.MAIN_META_PATH.read_text(encoding="utf-8"))
    convs = {c["id"]: c for c in map(json.loads, D.MAIN_CONV_PATH.read_text(encoding="utf-8").splitlines()) if c}

    rows = []
    for m in meta:
        if m["split"] != "q1_core":
            continue
        k = f"{m['id']}|{sum(1 for x in convs[m['id']]['messages'] if x['role'] == 'assistant') - 1}"
        nt, nub = by_k[k]
        rows.append({"id": m["id"], "manifest_key": k, "n_tokens": nt, "n_ubatches": nub})

    assert len(rows) == 144
    n_gt_512 = sum(r["n_tokens"] > 512 for r in rows)
    n_gt_1024 = sum(r["n_tokens"] > 1024 for r in rows)
    assert n_gt_512 == 144 and n_gt_1024 == 111

    payload = {
        "description": "ID-only token counts for Study 1 q1_core (144 rows, ZERO prompt or reply text) built from leak_main_meta.json + 20261202_013926_run_leak_main/manifest.json + conversation turn counts.",
        "source_hashes": {
            "leak_main_meta_json": sha256_file(H4B.MAIN_META_PATH),
            "run_leak_main_manifest_json": sha256_file(D.MAIN_LEAK_MAN),
            "conversations_jsonl": sha256_file(D.MAIN_CONV_PATH),
        },
        "n_rows": len(rows),
        "n_gt_512": n_gt_512,
        "n_gt_1024": n_gt_1024,
        "rows": rows,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size} bytes, sha256={sha256_file(OUT_JSON)})")
    print(f"Check: n_rows={len(rows)}, >512={n_gt_512}, >1024={n_gt_1024}")


if __name__ == "__main__":
    main()
