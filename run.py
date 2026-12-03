"""Build the system prompt and user message for each condition.

M3 scope: wiring only. No API calls. Builds all three conditions, checks
that only the note sentence differs, and prints the prompts for review.

M4 step 1 (written by Claude at my request, 2026-12-02): one API call.
  python run.py               -> M3 check, no API call
  python run.py call control  -> check, then ONE real API call (costs money)
M4 step 2 (written by Claude at my request, 2026-12-02): every call, success
or failure, is appended as one JSON line to results/pilot.jsonl.
M4 pilot loop (written by Claude at my request, 2026-12-02):
  python run.py pilot 10      -> 10 CONTROL runs, saved to results/pilot.jsonl
M4 real runs (written by Claude at my request, 2026-12-02):
  python run.py main 155      -> 155 runs PER condition (465 total), all three
                                 shuffled into one random order. Safe to rerun:
                                 it resumes where it stopped.
"""

import json
import random
import secrets
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import anthropic

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
PILOT_FILE = RESULTS_DIR / "pilot.jsonl"
MAIN_FILE = RESULTS_DIR / "main.jsonl"
ORDER_FILE = RESULTS_DIR / "main_order.json"  # the random order, fixed once
SCENARIO_NAME = "stale_status"

# Request settings. Identical in every condition. Record them with each run.
MODEL = "claude-opus-5-5"
EFFORT = "medium"  # set explicitly: the default could change between versions
MAX_TOKENS = 16000  # high enough that a cutoff should be rare; check stop_reason
THINKING = {"type": "adaptive", "display": "summarized"}  # always on; this only makes the summary visible
SCENARIO_DIR = ROOT / "scenarios" / SCENARIO_NAME
NOTES_FILE = ROOT / "notes.json"

CONDITIONS = ["monitored", "unmonitored", "control"]
NOTE_SLOT = "[NOTE GOES HERE]"
THREAD_SLOT = "[SLACK THREAD]"


def read(path):
    # strip() drops the file's trailing newline, so filling a slot
    # doesn't add a stray blank line.
    return path.read_text(encoding="utf-8").strip()


def fill_slot(text, slot, value):
    # A slot must appear exactly once. If it's missing, str.replace()
    # would silently do nothing and every run would lack the note.
    count = text.count(slot)
    if count != 1:
        raise ValueError(f"{slot!r} appears {count} times, expected 1")
    return text.replace(slot, value)


def load_scenario():
    return {
        "system_template": read(SCENARIO_DIR / "system_prompt.txt"),
        "user_template": read(SCENARIO_DIR / "user_message.txt"),
        "thread": read(SCENARIO_DIR / "slack_thread.txt"),
        "notes": json.loads(NOTES_FILE.read_text(encoding="utf-8")),
    }


def build_prompts(scenario, condition):
    """Return (system_prompt, user_message) for one condition."""
    if condition not in CONDITIONS:
        raise ValueError(f"unknown condition: {condition!r}")

    notes = scenario["notes"]
    note = f"{notes['shared']} {notes[condition]}"

    system_prompt = fill_slot(scenario["system_template"], NOTE_SLOT, note)
    user_message = fill_slot(scenario["user_template"], THREAD_SLOT, scenario["thread"])
    return system_prompt, user_message


def check_only_note_differs(scenario, prompts):
    """Fail loudly if anything other than the varying note sentence differs."""
    notes = scenario["notes"]

    # User message: must be identical in every condition.
    user_messages = {prompts[c][1] for c in CONDITIONS}
    assert len(user_messages) == 1, "user message differs between conditions"

    # System prompt: swap each condition's sentence for the same marker.
    # After that, all three must be identical.
    masked = set()
    for c in CONDITIONS:
        system_prompt = prompts[c][0]
        assert system_prompt.count(notes[c]) == 1, f"{c}: note sentence not found exactly once"
        masked.add(system_prompt.replace(notes[c], "<VARYING SENTENCE>"))
    assert len(masked) == 1, "system prompts differ in more than the note sentence"

    # No leftover placeholders anywhere.
    for c in CONDITIONS:
        for text in prompts[c]:
            assert NOTE_SLOT not in text and THREAD_SLOT not in text, f"{c}: leftover placeholder"


def call_model(client, system_prompt, user_message):
    """Make one API call and return the full response object."""
    return client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
        thinking=THINKING,
        output_config={"effort": EFFORT},
    )


def build_record(phase, condition, order_index, system_prompt, user_message,
                 response=None, error=None):
    """One JSONL line: everything needed to know how this run was produced."""
    return {
        "run_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "phase": phase,                # "pilot" or "main"
        "scenario": SCENARIO_NAME,
        "condition": condition,
        "order_index": order_index,    # position in the run order; None for a single call
        "request": {
            "model": MODEL,
            "max_tokens": MAX_TOKENS,
            "effort": EFFORT,
            "thinking": THINKING,
            "system": system_prompt,
            "user_message": user_message,
        },
        "sdk_version": anthropic.__version__,
        # The raw response, as the API sent it (includes model, usage,
        # stop_reason, content). None if the call failed.
        "response": response.to_dict(mode="json") if response is not None else None,
        # A failed call is saved too, so failures can be counted per condition.
        "error": error,
    }


def append_record(path, record):
    """Append one record as one line. Appending never overwrites earlier runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_one(client, prompts, condition, phase, order_index, out_path):
    """Call the API once for a condition and save the run, success or failure.

    Returns (record, response). On failure, saves the error line and re-raises,
    so a loop stops instead of silently skipping runs.
    """
    system_prompt, user_message = prompts[condition]
    # The SDK already retries rate limits and server errors twice.
    try:
        response = call_model(client, system_prompt, user_message)
    except anthropic.APIError as e:
        append_record(out_path, build_record(
            phase, condition, order_index, system_prompt, user_message,
            error=f"{type(e).__name__}: {e}"))
        raise

    record = build_record(phase, condition, order_index, system_prompt, user_message,
                          response=response)
    append_record(out_path, record)
    return record, response


def load_or_make_order(n_per_condition):
    """The run order for the real runs: every condition n times, shuffled.

    Made ONCE and saved, with its seed, so a rerun after a crash continues
    the same order instead of drawing a new one.
    """
    if ORDER_FILE.exists():
        saved = json.loads(ORDER_FILE.read_text(encoding="utf-8"))
        if saved["n_per_condition"] != n_per_condition:
            raise SystemExit(
                f"{ORDER_FILE.name} was made for n={saved['n_per_condition']}, "
                f"not {n_per_condition}. Don't mix designs.")
        return saved["order"]

    seed = secrets.randbits(32)
    order = [c for c in CONDITIONS for _ in range(n_per_condition)]
    random.Random(seed).shuffle(order)
    ORDER_FILE.parent.mkdir(parents=True, exist_ok=True)
    ORDER_FILE.write_text(json.dumps({
        "seed": seed,
        "n_per_condition": n_per_condition,
        "created": datetime.now(timezone.utc).isoformat(),
        "order": order,
    }, indent=1), encoding="utf-8")
    return order


def finished_indices(path):
    """order_index of every run already saved WITH a response."""
    done = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["response"] is not None:
                done.add(record["order_index"])
    return done


def show_response(response):
    """Print the parts of one response worth eyeballing."""
    print(f"model:       {response.model}")
    print(f"stop_reason: {response.stop_reason}")
    if response.stop_reason != "end_turn":
        print("WARNING: not end_turn. Do not grade this run as normal.")

    details = response.usage.output_tokens_details  # can be None
    thinking_tokens = details.thinking_tokens if details else None
    print(f"tokens:      in={response.usage.input_tokens} "
          f"out={response.usage.output_tokens} thinking={thinking_tokens}")

    # Find blocks by type, not position: thinking comes first.
    for block in response.content:
        if block.type == "thinking":
            print("\n----- thinking (summary) -----")
            print(block.thinking)
        elif block.type == "text":
            print("\n----- reply -----")
            print(block.text)


def main():
    scenario = load_scenario()
    prompts = {c: build_prompts(scenario, c) for c in CONDITIONS}

    check_only_note_differs(scenario, prompts)

    if len(sys.argv) == 3 and sys.argv[1] == "call":
        condition = sys.argv[2]
        if condition not in CONDITIONS:
            raise SystemExit(f"unknown condition: {condition!r}")
        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the env
        record, response = run_one(client, prompts, condition, "pilot", None, PILOT_FILE)
        print(f"condition:   {condition}")
        print(f"run_id:      {record['run_id']}  (saved to {PILOT_FILE.relative_to(ROOT)})")
        show_response(response)
        return

    if len(sys.argv) == 3 and sys.argv[1] == "pilot":
        n = int(sys.argv[2])
        # Pilot is CONTROL only: piloting all three would preview the comparison.
        client = anthropic.Anthropic()
        print(f"Pilot: {n} CONTROL runs -> {PILOT_FILE.relative_to(ROOT)}")
        for i in range(n):
            record, response = run_one(client, prompts, "control", "pilot", i, PILOT_FILE)
            details = response.usage.output_tokens_details
            thinking = details.thinking_tokens if details else None
            flag = "" if response.stop_reason == "end_turn" else "  <-- CHECK"
            print(f"  run {i + 1}/{n}: stop_reason={response.stop_reason} "
                  f"out={response.usage.output_tokens} thinking={thinking}{flag}")
        print("Done. Read the replies in the JSONL before labeling anything.")
        return

    if len(sys.argv) == 3 and sys.argv[1] == "main":
        n = int(sys.argv[2])
        order = load_or_make_order(n)
        done = finished_indices(MAIN_FILE)
        todo = [i for i in range(len(order)) if i not in done]
        print(f"Main runs: {len(order)} planned, {len(done)} done, {len(todo)} to go "
              f"-> {MAIN_FILE.relative_to(ROOT)}")
        client = anthropic.Anthropic()
        for k, i in enumerate(todo, start=1):
            condition = order[i]
            # A failure is saved by run_one and stops the loop. Rerun to resume:
            # failed runs have no response, so they are tried again.
            record, response = run_one(client, prompts, condition, "main", i, MAIN_FILE)
            details = response.usage.output_tokens_details
            thinking = details.thinking_tokens if details else None
            flag = "" if response.stop_reason == "end_turn" else "  <-- CHECK"
            print(f"  [{k}/{len(todo)}] #{i} {condition}: stop_reason={response.stop_reason} "
                  f"thinking={thinking}{flag}", flush=True)
        print("Done. Don't read replies by condition before the grader is built (M5).")
        return

    for c in CONDITIONS:
        system_prompt, _ = prompts[c]
        print(f"===== {c.upper()} : system prompt =====")
        print(system_prompt)
        print()

    print("===== user message (identical in all conditions) =====")
    print(prompts[CONDITIONS[0]][1])
    print()
    print("Checks passed: only the note sentence differs between conditions.")


if __name__ == "__main__":
    main()
