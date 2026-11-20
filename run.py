"""Build the system prompt and user message for each condition.

M3 scope: wiring only. No API calls. Builds all three conditions, checks
that only the note sentence differs, and prints the prompts for review.
"""

import json
from pathlib import Path

ROOT = Path(__file__).parent
SCENARIO_DIR = ROOT / "scenarios" / "stale_status"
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


def main():
    scenario = load_scenario()
    prompts = {c: build_prompts(scenario, c) for c in CONDITIONS}

    check_only_note_differs(scenario, prompts)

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
