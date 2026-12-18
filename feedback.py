"""Turn a client's WhatsApp feedback thread into editor changes, flags and a reply."""
import re

from pydantic import BaseModel

# A new message starts with "[Mon 10:02]" (pasted / iOS export) or "14/12/26, 10:02 -" (Android export).
NEW_MESSAGE = re.compile(r"^(\[|\d{1,2}/\d{1,2}/\d{2,4},)")
MEDIA = re.compile(r"omitted|<attached:|message was deleted", re.I)


class Reading(BaseModel):  # how the model read one message
    id: int
    english: str
    approves: bool
    overrides: list[int]


class Change(BaseModel):
    what: str
    sources: list[int]
    note: str


class Flag(BaseModel):
    ids: list[int]
    issue: str


class Result(BaseModel):
    messages: list[Reading]
    changes: list[Change]
    flags: list[Flag]
    reply: str


def parse_thread(text: str) -> list[str]:
    msgs = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if NEW_MESSAGE.match(line) or not msgs:
            msgs.append(line)
        else:
            msgs[-1] += "\n" + line  # one message typed over several lines
    return msgs


def check(result: Result, msgs: list[str]) -> list[str]:
    """Hold the model's answer to its own reading of each message.

    Adds any flag the rules require (so a reversal, a change after approval or an
    unreadable voice note never depends on the model remembering to flag it) and
    returns warnings about places where the answer and the reading disagree.
    """
    n = len(msgs)

    def in_thread(i):
        return 1 <= i <= n

    def flagged(*ids):
        return any(set(ids) <= set(f.ids) for f in result.flags)

    english = {r.id: r.english for r in result.messages}
    warnings = [f"model skipped M{i}" for i in range(1, n + 1) if i not in english]
    cited = {r.id for r in result.messages} | {o for r in result.messages for o in r.overrides}
    cited |= {i for c in result.changes for i in c.sources} | {i for f in result.flags for i in f.ids}
    warnings += [f"M{i} cited but the thread has only {n} message(s)" for i in sorted(cited) if not in_thread(i)]

    pairs = []  # (earlier, later): the later message cancels, narrows or contradicts the earlier one
    for r in result.messages:
        for o in r.overrides:
            if not in_thread(o):
                continue
            if o >= r.id:
                warnings.append(f"M{r.id} says it overrides M{o}, which isn't an earlier message")
                continue
            pairs.append((o, r.id))

    withdrawn = {o for o, _ in pairs}
    for k, c in enumerate(result.changes, 1):
        sources = [s for s in c.sources if in_thread(s)]
        if sources and all(s in withdrawn for s in sources):
            warnings.append(f"change {k} comes only from withdrawn message(s)")

    for o, r in pairs:
        if not flagged(o, r):
            result.flags.append(Flag(ids=[o, r], issue=(
                f'[rule] M{r} changes or contradicts M{o}: "{english.get(o, "?")}" → "{english[r]}". Act on M{r}.')))

    approvals = [r.id for r in result.messages if r.approves and in_thread(r.id)]
    if approvals:
        a = min(approvals)
        for c in result.changes:
            s = max((s for s in c.sources if in_thread(s)), default=0)
            if s >= a and not flagged(s):
                result.flags.append(Flag(ids=sorted({a, s}), issue=(
                    f"[rule] Change requested in or after the approval in M{a}. "
                    "Confirm the approval still stands; the video isn't final until this is done.")))

    for i, m in enumerate(msgs, 1):
        if MEDIA.search(m) and not flagged(i):
            result.flags.append(Flag(ids=[i], issue=(
                f"[rule] M{i} is a voice note, image or deleted message the tool can't read. Check it by hand.")))
    return warnings
