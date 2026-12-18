"""Turn a client's WhatsApp feedback thread into editor changes, flags and a reply.

Usage: python feedback.py thread.txt    (or paste the chat in: pbpaste | python feedback.py)
"""
import os
import re
import sys
from pathlib import Path

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

MODEL = "gemini-4-hydrogen"

SYSTEM_PROMPT = """\
You help a video agency turn a client's WhatsApp feedback on a video (usually an Instagram reel) into work for the editor.

Clients write in English, Hindi or a mix of both (Hinglish), in Roman or Devanagari script, casually and in fragments. They change their minds: a later message can cancel, narrow or contradict an earlier one, and the editor must act only on where the client ended up. Different people on the client's side may also disagree with each other.

You get the thread as numbered messages (M1, M2, ...) in the order they were sent, each with its time and sender. Fill in:

messages: one entry for every message, in order.
- id: the message number.
- english: what it means, in one plain English line.
- approves: true only if it signs off on the video as a whole ("approved", "looks good", "chalega", "baaki sab theek"), even if the same message also asks for a change. Saying one element is fine ("music is fine", "price size is fine") or "overall ok but..." is not approval: it is an override or feedback, because a false approval makes every later change look like a post-approval surprise.
- overrides: numbers of earlier messages this one cancels, reverses, narrows or contradicts, including when one person contradicts another. Empty if none.

changes: the editor's final to-do list after applying every message in order.
- what: one specific instruction that names the element (logo, caption, music, end card...). Copy the client's values (dates, numbers, names, colours) exactly; never invent a value they didn't give.
- sources: the numbers of the messages it comes from.
- note: what the editor must check or decide because the client was vague (how much bigger, which caption, which shade). Empty if nothing.
Leave out anything withdrawn. List a repeated request once. If two people disagree and nobody settled it, leave that change out and flag it.

flags: for the account manager, only in these cases: a message that contradicts or changes something said or approved earlier; people on the client's side who disagree; a change that arrives with or after an approval. Say what conflicts, what you assumed and what to check, and cite the message numbers in ids. Vagueness goes in notes, not flags.

reply: a short, warm WhatsApp reply to the client, from the agency, written the way the client writes: Hinglish (Roman script) if any of their messages is Hinglish, Hindi if they wrote Hindi, English only if every message is English. Confirm the final changes in plain words. If they withdrew something, say it stays as is. Never confirm work you can't see: for a voice note, image or deleted message, say you'll check it and come back, because nobody has read it yet. Ask a question only if the editor can't start without the answer, for example when two people disagree. Don't promise a delivery time.

When unsure, say so in a note or flag instead of guessing.
"""

# A new message starts with "[Mon 10:02]" (pasted / iOS export) or "14/12/26, 10:02 -" (Android export).
NEW_MESSAGE = re.compile(r"^(\[|\d{1,2}/\d{1,2}/\d{2,4},)")
MEDIA = re.compile(r"omitted|<attached:|file attached|deleted this message|message was deleted", re.I)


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
        line = line.strip().lstrip("\u200e")  # iOS puts an invisible left-to-right mark before attachment lines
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


class QuotaExceeded(SystemExit):
    """Gemini answered 429: the free tier's per-minute or per-day cap is used up."""


def load_env(path: Path = Path(__file__).with_name(".env")) -> None:
    # shortcut: reads plain KEY=value lines only; switch to python-dotenv if quoting or export lines are needed
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def ask_model(msgs: list[str]) -> Result:
    load_env()
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY in .env (see README).")
    thread = "\n".join(f"M{i}: {m}" for i, m in enumerate(msgs, 1))
    client = genai.Client(api_key=key)  # keep a reference: a discarded Client closes its connection mid-call
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=thread,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=Result,  # Gemini must return JSON in exactly this shape
            ),
        )
    except errors.APIError as e:
        if e.code == 429:
            raise QuotaExceeded("Gemini free-tier limit reached (429). The daily quota resets at "
                                "midnight Pacific; or use a paid key.") from e
        raise
    if response.parsed is None:  # blocked, cut off, or JSON that doesn't fit the shape
        reason = response.candidates[0].finish_reason if response.candidates else response.prompt_feedback
        raise SystemExit(f"Gemini returned no usable answer (reason: {reason}).")
    return response.parsed


def analyze(text: str) -> tuple[list[str], Result, list[str]]:
    msgs = parse_thread(text)
    if not msgs:
        raise SystemExit("No messages found: pass a thread file or pipe the text in.")
    result = ask_model(msgs)
    return msgs, result, check(result, msgs)


def when(msg: str) -> str:
    """The timestamp a message starts with, for printing next to what came from it."""
    bracket = re.match(r"\[([^\]]*)\]", msg)
    if bracket:
        return bracket.group(1)
    if " - " in msg:
        return msg.split(" - ", 1)[0]
    return msg[:16]


def render(msgs: list[str], result: Result, warnings: list[str]) -> str:
    def whens(ids):
        return ", ".join(when(msgs[i - 1]) for i in ids if 1 <= i <= len(msgs))

    out = ["CHANGES FOR EDITOR"]
    for k, c in enumerate(result.changes, 1):
        out.append(f"{k}. {c.what} [{whens(c.sources)}]")
        if c.note:
            out.append(f"   ↳ {c.note}")
    out += ["", "FLAGS"] + [f"⚠ {f.issue} [{whens(f.ids)}]" for f in result.flags]
    out += ["", "REPLY TO CLIENT", result.reply]
    out += ["", "HOW EACH MESSAGE WAS READ"] + [f"M{r.id} [{whens([r.id])}] {r.english}" for r in result.messages]
    out += ["", "CHECKS"] + (warnings or ["✓ every message read, all citations valid"])
    return "\n".join(out)


def main() -> None:
    text = Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else sys.stdin.read()
    print(render(*analyze(text)))


if __name__ == "__main__":
    main()
