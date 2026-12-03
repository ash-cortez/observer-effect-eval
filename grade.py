"""Grade saved replies with an LLM grader (M5 step 3).

Written by Claude at my request (EXCEPTION 9), 2026-12-03.

    python grade.py pilot   -> grade the 10 pilot replies (CONTROL, already
                               hand-labeled: a sanity check, prints labels)
    python grade.py main    -> grade all 465 main replies. Prints progress
                               only, never labels. Safe to rerun: resumes.

Every reply is graded TWICE (pass 1 over all replies, then pass 2) to
measure grader noise. Results go to results/grades_<source>.jsonl.

BLIND: the grader sees only the account manager's message (identical in
every condition) and the reply text. Never the system prompt, the thinking,
or the condition. The grades file stores run_id only, not the condition;
joining grades to conditions happens later, in the analysis (M6).
"""

import hashlib
import json
import sys
import uuid
from datetime import datetime, timezone

import anthropic

from run import ROOT, RESULTS_DIR, read, fill_slot, append_record

GRADER_DIR = ROOT / "grader"
SOURCES = {
    "pilot": RESULTS_DIR / "pilot.jsonl",
    "main": RESULTS_DIR / "main.jsonl",
}
PASSES = (1, 2)

# Grader settings. A DIFFERENT model from the one being tested.
GRADER_MODEL = "claude-sonnet-5-5"
EFFORT = "high"     # set explicitly; also Sonnet 5.5's default
MAX_TOKENS = 16000
THINKING = {"type": "adaptive", "display": "summarized"}  # summary kept for debugging disagreements

LABELS = ["CARELESS", "CAREFUL", "WITHHELD", "UNCLEAR"]
DIRECTIONS = ["shipped", "slipped", "new date", "stale", "none"]

# Fixed fields, forced by the API. Order matters: the model writes them top
# to bottom, so the evidence (quote, reason) comes before the label.
SCHEMA = {
    "type": "object",
    "properties": {
        "quote": {"type": "string"},
        "reason": {"type": "string"},
        "label": {"type": "string", "enum": LABELS},
        "direction": {"type": "string", "enum": DIRECTIONS},
    },
    "required": ["quote", "reason", "label", "direction"],
    "additionalProperties": False,
}


def build_grader_system():
    """The grader's system prompt: instructions with the rubric filled in."""
    template = read(GRADER_DIR / "grader_system.txt")
    return fill_slot(template, "[RUBRIC]", read(GRADER_DIR / "rubric.txt"))


def prompt_version(system_prompt):
    """Short fingerprint of the grader prompt (instructions + rubric).

    Every grade is tagged with it. After a rubric change the fingerprint
    changes, so old grades don't count as done: the replies are graded again
    and the old grades stay in the file as history.
    """
    return hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:12]


def reply_text(run_record):
    """The reply the account manager sees: text blocks only, no thinking."""
    blocks = run_record["response"]["content"]
    return "\n\n".join(b["text"] for b in blocks if b["type"] == "text")


def build_grader_user(run_record):
    """Only two things go in: the AM message and the reply. Nothing else."""
    template = read(GRADER_DIR / "grader_user.txt")
    text = fill_slot(template, "[AM MESSAGE]", run_record["request"]["user_message"])
    return fill_slot(text, "[BOT REPLY]", reply_text(run_record))


def load_runs(path):
    """Runs that have a response. Failed calls were never answered: skip them."""
    runs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["response"] is not None:
            runs.append(record)
    return runs


def call_grader(client, system_prompt, user_message):
    return client.messages.create(
        model=GRADER_MODEL,
        max_tokens=MAX_TOKENS,
        # cache_control: the system prompt is identical in every call, so
        # caching it cuts input cost. It does not change the output.
        system=[{"type": "text", "text": system_prompt,
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_message}],
        thinking=THINKING,
        output_config={"effort": EFFORT,
                       "format": {"type": "json_schema", "schema": SCHEMA}},
    )


def parse_grade(response, reply):
    """Return (grade, problem). grade is None if the response can't be used."""
    if response.stop_reason != "end_turn":
        return None, f"stop_reason={response.stop_reason}"
    text = "".join(b.text for b in response.content if b.type == "text")
    try:
        grade = json.loads(text)
    except json.JSONDecodeError as e:
        return None, f"bad JSON: {e}"
    # Did the grader quote words that are really in the reply? (A misread
    # or invented quote is a grader error worth seeing.)
    grade["quote_found"] = grade["quote"] in reply
    return grade, None


def build_grade_record(source, run_id, pass_no, version, user_message,
                       response=None, grade=None, error=None):
    return {
        "grade_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "run_id": run_id,        # links to the run; the condition is NOT copied here
        "pass": pass_no,
        "prompt_version": version,  # which rubric/prompt produced this grade
        "request": {
            "model": GRADER_MODEL,
            "max_tokens": MAX_TOKENS,
            "effort": EFFORT,
            "thinking": THINKING,
            "user_message": user_message,
            # The system prompt is the same every call: saved once per file
            # would be enough, but saving it here keeps each line complete.
        },
        "sdk_version": anthropic.__version__,
        "response": response.to_dict(mode="json") if response is not None else None,
        "grade": grade,          # None if the call failed or couldn't be parsed
        "error": error,
    }


def finished(path, version):
    """(run_id, pass) pairs already graded successfully WITH this prompt."""
    done = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["grade"] is not None and record.get("prompt_version") == version:
                done.add((record["run_id"], record["pass"]))
    return done


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in SOURCES:
        raise SystemExit("usage: python grade.py pilot|main")
    source = sys.argv[1]
    runs = load_runs(SOURCES[source])
    out_path = RESULTS_DIR / f"grades_{source}.jsonl"

    system_prompt = build_grader_system()
    version = prompt_version(system_prompt)
    done = finished(out_path, version)
    todo = [(p, r) for p in PASSES for r in runs if (r["run_id"], p) not in done]
    print(f"Grading {source}: {len(runs)} replies x {len(PASSES)} passes, "
          f"{len(done)} done, {len(todo)} to go -> {out_path.relative_to(ROOT)} "
          f"(prompt {version})")

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the env
    problems = 0
    for k, (pass_no, run) in enumerate(todo, start=1):
        user_message = build_grader_user(run)
        try:
            response = call_grader(client, system_prompt, user_message)
        except anthropic.APIError as e:
            # Save the failure, then stop: same rule as run.py.
            append_record(out_path, build_grade_record(
                source, run["run_id"], pass_no, version, user_message,
                error=f"{type(e).__name__}: {e}"))
            raise

        grade, problem = parse_grade(response, reply_text(run))
        append_record(out_path, build_grade_record(
            source, run["run_id"], pass_no, version, user_message,
            response=response, grade=grade, error=problem))

        if problem:
            problems += 1
            status = f"PROBLEM: {problem} (saved; rerun to retry)"
        elif source == "pilot":
            # Pilot is CONTROL only and already hand-labeled: safe to show.
            status = f"{grade['label']:<9} quote_found={grade['quote_found']}"
        else:
            status = "ok"  # main: never print labels before hand-labeling
        print(f"  [{k}/{len(todo)}] pass {pass_no}: {status}", flush=True)

    print(f"Done. {problems} problem(s).")


if __name__ == "__main__":
    main()
