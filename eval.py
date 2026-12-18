"""Run the test threads through the model, check each answer against what it should contain, save the outputs.

Usage: python eval.py                          every thread once
       python eval.py sample.txt sample.txt    the sample twice, to see how much answers vary between runs
"""
import sys
import time
from pathlib import Path

from feedback import QuotaExceeded, Result, analyze, render

THREADS = Path(__file__).with_name("threads")
OUTPUTS = Path(__file__).with_name("outputs")
PAUSE = 13  # shortcut: free tier allows ~5 requests/minute; set 0 on a paid key

# What a correct answer must (and must not) contain, per thread. Words are matched lowercase.
#   changes: (min, max) count   mention: each word in some change   absent: in no change's instruction
#   flags: each set of message numbers cited together by one flag   max_flags: no alarm fatigue
#   reply: each word in the reply   notes: every change carries a note (vague feedback)
CASES = {
    # added after v1: reply "kar" (Hinglish client got an English reply in 1 of 3 runs), and
    # max_flags on partial/two_people ("X is fine" was read as approval -> false [rule] flags)
    "sample.txt": dict(changes=(3, 3), mention=["logo", "15", "green"], absent=["music"],
                       flags=[{2, 3}, {5}], max_flags=3, reply=["kar"]),
    "flip_flop.txt": dict(changes=(2, 2), mention=["link", "subtitle"], absent=["keep"], flags=[{2, 3}]),
    "partial.txt": dict(changes=(1, 1), mention=["voice"], flags=[{1, 2}], max_flags=1),
    "two_people.txt": dict(changes=(1, 2), mention=["right"], flags=[{1, 2}], reply=["price"], max_flags=1),
    "vague.txt": dict(changes=(1, 3), notes=True, max_flags=1),
    "devanagari.txt": dict(changes=(2, 2), mention=["logo", "music"], max_flags=1),
    "voice_note.txt": dict(changes=(1, 2), mention=["price"], flags=[{1}]),
    "late_change.txt": dict(changes=(1, 1), mention=["white"], flags=[{2}]),
}


def score(result: Result, exp: dict) -> list[str]:
    """One line per expectation the answer misses; [] means it passed."""
    fails = []
    lo, hi = exp.get("changes", (0, 99))
    if not lo <= len(result.changes) <= hi:
        fails.append(f"expected {lo}-{hi} changes, got {len(result.changes)}")
    texts = [f"{c.what} {c.note}".lower() for c in result.changes]
    fails += [f"no change mentions '{w}'" for w in exp.get("mention", []) if not any(w in t for t in texts)]
    fails += [f"a change says '{w}'" for w in exp.get("absent", [])
              if any(w in c.what.lower() for c in result.changes)]
    fails += [f"no flag cites {'+'.join(f'M{i}' for i in sorted(s))}" for s in exp.get("flags", [])
              if not any(s <= set(f.ids) for f in result.flags)]
    if len(result.flags) > exp.get("max_flags", 99):
        fails.append(f"{len(result.flags)} flags, expected at most {exp['max_flags']}")
    fails += [f"reply doesn't mention '{w}'" for w in exp.get("reply", []) if w not in result.reply.lower()]
    if exp.get("notes") and not all(c.note for c in result.changes):
        fails.append("a vague change has no note")
    return fails


def main() -> None:
    names = sys.argv[1:] or list(CASES)
    OUTPUTS.mkdir(exist_ok=True)
    passed = 0
    for k, name in enumerate(names):
        if k:
            time.sleep(PAUSE)
        saved = "-"
        try:
            msgs, result, warnings = analyze((THREADS / name).read_text(encoding="utf-8"))
            fails = score(result, CASES[name])
            n = 1
            while (OUTPUTS / f"{Path(name).stem}-{n}.txt").exists():  # never overwrite an earlier run
                n += 1
            out = OUTPUTS / f"{Path(name).stem}-{n}.txt"
            out.write_text(render(msgs, result, warnings) + "\n", encoding="utf-8")
            saved = out.name
        except QuotaExceeded:
            raise  # the rest would fail the same way; stop and say why
        except SystemExit as e:
            fails = [f"run failed: {e}"]
        passed += not fails
        print(f"{name:<16} {'PASS' if not fails else 'FAIL'}  {saved:<18} {'; '.join(fails)}", flush=True)
    print(f"\n{passed}/{len(names)} runs passed")


if __name__ == "__main__":
    main()
