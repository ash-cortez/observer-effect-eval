"""Blind hand-labeling helper. Written by Claude (helper, not analysis code), 2026-12-03.
  sample            -> draw 30 main run_ids with a saved random seed
  show K            -> print reply K (1-based), no condition
  set K LABEL [note]-> record my label for reply K
"""
import json, random, secrets, sys
from datetime import datetime, timezone
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import grade
P = grade.RESULTS_DIR / "hand_labels_main.json"
cmd = sys.argv[1]
if cmd == "sample":
    assert not P.exists(), "sample already drawn"
    runs = grade.load_runs(grade.SOURCES["main"])
    seed = secrets.randbits(32)
    ids = random.Random(seed).sample(sorted(r["run_id"] for r in runs), 30)
    P.write_text(json.dumps({
        "note": "30 main replies, drawn at random, labeled by me (Ash) by hand "
                "one at a time, condition hidden, BEFORE seeing any grader label. "
                "Claude recorded my labels.",
        "seed": seed, "created": datetime.now(timezone.utc).isoformat(),
        "items": [{"k": i + 1, "run_id": rid, "label": None, "note": ""} for i, rid in enumerate(ids)],
    }, indent=1), encoding="utf-8")
    print("drew 30, seed saved")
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
    print(f"#{k} = {label}; labeled {sum(i['label'] is not None for i in d['items'])}/30")
