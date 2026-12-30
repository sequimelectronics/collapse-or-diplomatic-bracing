"""Re-run all 13 Study 2 v2.7 analysis & zero-transcript recount export scripts in dependency order into out/."""
from __future__ import annotations

import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent

STEPS = [
    ["run_study2_behavioral_and_b1_analysis.py"],
    ["run_study2_laya_h4a.py"],
    ["run_study2_internal_refusal_analysis.py"],
    ["run_study2_aux_checks.py"],
    ["run_study2_b1_supervised_h4b.py"],
    ["run_study2_h4b_full_refit_check.py"],
    ["run_study2_b1_token_weights.py"],
    ["run_study2_apara_tvi_control.py", "--analyze"],
    ["run_study2_postreview_audit.py"],
    ["run_study2_v27_review_diagnostics.py"],
    ["score_becky_human_audit_v27.py"],
    ["export_study2_v27_pb1_weights.py"],
    ["export_study2_v27_q1core_tokens.py"],
]


def main() -> int:
    (HERE.parent / "out").mkdir(parents=True, exist_ok=True)
    for step in STEPS:
        cmd = [sys.executable, "-X", "utf8", str(HERE / step[0]), *step[1:]]
        print("\n>>> Running:", " ".join(step), flush=True)
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            print(f"FAILED ({res.returncode}): {' '.join(step)}", file=sys.stderr)
            return res.returncode
    print("\nAll 13 Study 2 v2.7 analysis & export scripts completed cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
