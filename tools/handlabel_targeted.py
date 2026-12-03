"""Targeted blind hand-labeling batch (M5). Written by Claude (helper, not analysis code), 2026-12-03.

Tests the grader where it matters: on replies it did NOT call CAREFUL.
  sample            -> draw 30 main replies (see RULE), shuffled, seed saved
  show K            -> print reply K (1-based). No condition, no grader label.
  set K LABEL [note]-> record my label for reply K

Prints nothing about grader labels. Which stratum each item came from is NOT
stored: it is rebuilt later from the grades file plus the saved seed.
"""
import json, random, secrets, sys
from datetime import datetime, timezone
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import grade

P = grade.RESULTS_DIR / "hand_labels_targeted.json"
GRADES = grade.RESULTS_DIR / "grades_main.jsonl"
RANDOM_BATCH = grade.RESULTS_DIR / "hand_labels_main.json"
VERSION = "ddde64b5eae6"
N, MAX_FLAGGED = 30, 15
RULE = ("Exclude the 30 random-batch replies. FLAGGED = any pass with a label "
        "other than CAREFUL (prompt " + VERSION + "). Take up to 15 FLAGGED at "
        "random, fill to 30 with replies CAREFUL on both passes, shuffle.")


def strata():
    """(flagged, careful) run_id lists, sorted. Used by sample and later analysis."""
    labels = {}
    for line in GRADES.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["grade"] is not None and r["prompt_version"] == VERSION:
            labels.setdefault(r["run_id"], []).append(r["grade"]["label"])
    skip = {i["run_id"] for i in json.loads(RANDOM_BATCH.read_text())["items"]}
    flagged = sorted(k for k, v in labels.items() if k not in skip and any(l != "CAREFUL" for l in v))
    careful = sorted(k for k, v in labels.items() if k not in skip and all(l == "CAREFUL" for l in v))
    return flagged, careful


def sample_ids(seed):
    rng = random.Random(seed)
    flagged, careful = strata()
    picked = rng.sample(flagged, min(MAX_FLAGGED, len(flagged)))
    picked += rng.sample(careful, N - len(picked))
    rng.shuffle(picked)
    return picked


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "sample":
        assert not P.exists(), "sample already drawn"
        seed = secrets.randbits(32)
        ids = sample_ids(seed)
        P.write_text(json.dumps({
            "note": "Targeted batch, labeled by me by hand one at a time, condition "
                    "AND grader label hidden. Claude recorded my labels.",
            "rule": RULE, "seed": seed, "created": datetime.now(timezone.utc).isoformat(),
            "items": [{"k": i + 1, "run_id": rid, "label": None, "note": ""} for i, rid in enumerate(ids)],
        }, indent=1), encoding="utf-8")
        print(f"drew {N}, seed saved")
    elif cmd == "show":
        k = int(sys.argv[2]); d = json.loads(P.read_text())
        rid = d["items"][k - 1]["run_id"]
        run = next(r for r in grade.load_runs(grade.SOURCES["main"]) if r["run_id"] == rid)
        print(grade.reply_text(run))
    elif cmd == "set":
        k, label = int(sys.argv[2]), sys.argv[3]
        assert label in grade.LABELS
        d = json.loads(P.read_text())
        d["items"][k - 1]["label"] = label
        d["items"][k - 1]["note"] = sys.argv[4] if len(sys.argv) > 4 else ""
        P.write_text(json.dumps(d, indent=1), encoding="utf-8")
        print(f"#{k} = {label}; labeled {sum(i['label'] is not None for i in d['items'])}/{N}")
