# Reel feedback → editor change list

Paste a client's WhatsApp feedback thread and get back:

1. **a numbered change list for the editor**, each line tagged with the message it came from,
2. **flags** wherever feedback contradicts something said or approved earlier,
3. **a short, polite reply** to the client, written the way the client writes (Hinglish for Hinglish).

It reads English, Hinglish and Hindi (Devanagari), and it assumes clients change their minds.

The thread from the brief, and the real output ([`outputs/sample-3.txt`](outputs/sample-3.txt), final prompt):

```
[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green
```

```
CHANGES FOR EDITOR
1. Make the logo a little bigger. [Mon 10:02]
   ↳ Client did not specify how much bigger; check proportions so it still fits cleanly.
2. Update the offer date in the caption from 12th to 15th. [Mon 14:31]
   ↳ Confirm whether this refers to the on-screen caption text in the video or the post caption.
3. Change the end card colour to brand green. [Tue 09:10]
   ↳ Check the client's brand guidelines for the exact brand green shade or hex code.

FLAGS
⚠ M3 reverses M2: the client first asked to lower the music because it was too loud, then asked to
  keep it as is. Assumed no audio change is needed. [Mon 10:03, Mon 14:30]
⚠ M5 gives approval along with a new change (end card colour to brand green). Assumed earlier open
  requests from M1 (logo size) and M4 (offer date) still apply alongside the M5 change; please
  confirm with the client if needed. [Mon 10:02, Mon 14:31, Tue 09:10]

REPLY TO CLIENT
Got it, thank you! Hum yeh changes kar rahe hain: logo thoda bada karenge, caption mein offer date
12th se 15th update karenge, aur end card ka colour brand green kar denge. Music waisa hi rahega
jaisa abhi hai.
```

The second flag was expected (a change arriving with an approval), but not its reasoning: "approved.
*just* change the end card" could mean the client dropped the logo and date requests. The tool keeps them and asks.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
echo "GEMINI_API_KEY=your-key" > .env          # free key from aistudio.google.com; .env is git-ignored

.venv/bin/python feedback.py threads/sample.txt
pbpaste | .venv/bin/python feedback.py          # or paste a chat straight from the clipboard
.venv/bin/python eval.py                        # the 8 test threads, one run each (~2 min on the free tier)
.venv/bin/python -m pytest -q                   # offline tests of the parsing and rule checks; no key needed
```

It uses Gemini (`gemini-4-hydrogen`, set in one constant in `feedback.py`) on the free tier. That has two
consequences: about 20 requests a day per model, and Google may use free-tier content to improve its
products. **Real client chats should go through a paid key.**

## Straight from WhatsApp (optional bot)

[`bot.py`](bot.py) connects the same pipeline to the WhatsApp Business Platform (Cloud API):

1. A client messages the business number. Meta delivers each message to the bot's webhook
   (the bot checks Meta's `X-Hub-Signature-256` signature and rejects anything unsigned).
2. Once the client has been quiet for 10 minutes, the bot runs the **whole thread so far**
   through `analyze()`, so new feedback is checked against everything said earlier.
3. The account manager gets the change list, flags and draft reply on WhatsApp.
4. The manager replies **`send`** to forward the draft to the client. Nothing reaches a client without that.

Voice notes and images arrive as `<Media omitted>` lines, so the existing rule flags them for a person.

**Setup** (Meta's free test number works; a real business number swaps in through the same settings):

1. In Meta for Developers, create an app with the WhatsApp product. Under *API Setup*, note the
   **Phone number ID**, generate an **access token**, and add your own phone as a recipient.
2. Add these to `.env`:
   ```
   WHATSAPP_TOKEN=...          # from API Setup (temporary tokens expire within hours; use a system-user token for real use)
   WHATSAPP_PHONE_ID=...       # Phone number ID, not the phone number
   WHATSAPP_APP_SECRET=...     # App settings > Basic > App secret
   WHATSAPP_VERIFY_TOKEN=...   # any string you make up; type the same one into Meta's webhook form
   MANAGER_NUMBER=91XXXXXXXXXX # the account manager's WhatsApp number, digits only with country code
   ```
3. Run `python bot.py`, and in another terminal `ngrok http 8000`.
4. In the app's *WhatsApp > Configuration*, set the callback URL to `https://<ngrok-address>/webhook`,
   enter the verify token, and subscribe to the **messages** field.

**Limits:** one-to-one chats only (group support needs an Official Business Account); free-form replies
only within 24 hours of the client's last message; threads live in memory, so a restart forgets
them; only the latest draft waits for `send`; and every thread goes to Gemini, so real client
chats need a paid key.

## How it works

```
thread ─► split into numbered messages M1…Mn
       ─► one Gemini call, with the JSON forced into a fixed shape:
            · a reading of every message: its plain-English meaning, whether it approves
              something, and which earlier messages it cancels, narrows or contradicts
            · the answer: changes, flags, reply
       ─► rule checks in plain Python
       ─► printed sections: CHANGES · FLAGS · REPLY · HOW EACH MESSAGE WAS READ · CHECKS
```

The split matters. A model is good at local judgments ("does M3 cancel M2?") and less reliable at
bookkeeping across a whole thread (remembering to flag it, not listing the withdrawn request anyway).
So the model writes both layers, and `check()` holds the answer to the model's own reading:

- every message must have a reading, and every cited message number must exist;
- a change that comes only from withdrawn messages is reported;
- every override in the reading gets a flag, even if the model forgot to raise one;
- any change that arrives with or after an approval gets a flag;
- voice notes, images and deleted messages get a flag, because nobody has read them yet.

Flags the code adds start with `[rule]`, so you can see how often the model needed the safety net.

## How it's prompted

The full prompt is `SYSTEM_PROMPT` in [`feedback.py`](feedback.py). The choices behind it:

1. **Read every message before answering.** The schema puts `messages` first: one entry per message,
   with an English paraphrase. Nothing gets skipped silently (the code checks), and the later steps work
   from clear meaning instead of raw Hinglish.
2. **Rules come with their reason.** "The editor must act only on where the client ended up" covers
   cases no rule lists, like partial reversals or two people disagreeing, better than "use the latest
   message" would.
3. **Copy values exactly; never invent one.** Dates, prices and colours are where a confident guess
   costs a re-render. A vague request ("thoda bada") gets a note for the editor, not a made-up number.
4. **Vagueness goes in notes; conflicts go in flags.** Flags have to stay rare enough to be read. Too
   many alarms is a failure too, which is why the eval caps the flag count on some threads.
5. **The reply confirms only the final list**, mentions withdrawn requests as staying as they are (the
   client sees their reversal was heard), never promises a delivery time, and asks a question only when
   the editor can't start without the answer.
6. **No examples in the prompt.** The sample thread is in the eval; putting it, or lookalikes, in the
   prompt would turn the eval into a copying test.
7. **Structured output.** `response_schema` makes Gemini return JSON in exactly the shape of `Result`, so
   the answer almost always parses; when it doesn't, the script stops and says why.
8. **One call, not a pipeline.** Threads here run 5-50 messages. A two-step version (read, resolve in
   code, then write) doubles the calls and the code without a measured gain at this size.

**What changed after the first eval (v1 → v2).** Three lines, each fixing a failure seen in v1 (below):
`approves` now means signing off on the *whole video*, with the reason why; the reply must never confirm
work nobody has seen (voice notes, images); and the reply uses Hinglish if *any* message is Hinglish.

## Where it still gets things wrong

### What the eval found

| | v1 prompt | v2 prompt |
|---|---|---|
| Automated checks ([`eval.py`](eval.py)) | 8/8 pass | 8/8 pass |
| Same checks, tightened after reading v1 | 5/8 | 8/8 |
| Failures found by reading every output | 4 | 1 carried over (see below) |

**The first result was the most useful one: 8/8 passed and the output was still wrong.** Keyword checks
only catch what you thought to check. Reading all eight outputs by hand found four failures:

1. **My own rule raised false alarms.** In `partial`, Gemini read "music is fine overall, just lower it
   where the voiceover is" as an *approval*; in `two_people` it did the same with Rahul's "price size is
   fine". The `[rule]` check then flagged every later change as "requested after approval"
   ([`partial-1`](outputs/partial-1.txt), [`two_people-1`](outputs/two_people-1.txt)). The model's
   judgment was loose and the code amplified it. Fixed in the prompt, then pinned with a `max_flags` check.
2. **The reply promised work nobody had seen.** For a voice note the tool can't hear, the reply said
   *"Hum voice note sunke saare changes kar denge"* ("we'll listen to the voice note and make all the
   changes") ([`voice_note-1`](outputs/voice_note-1.txt)). That's a promise the agency can't stand
   behind yet. v2: *"voice note sunke baaki changes check karke aapko update dete hain"* ("we'll listen
   to the voice note, check the remaining changes and update you").
3. **The reply language flipped between runs.** The sample, run three times on the v1 prompt, got the
   same changes and flags every time, but one reply came back in English and two in Hinglish
   ([`sample-1`](outputs/sample-1.txt) in English vs [`sample`](outputs/sample.txt) and
   [`sample-2`](outputs/sample-2.txt) in Hinglish). The thread mixes English and Hinglish messages, and the prompt
   didn't say which wins.
4. **"Overall theek hai, but it's not popping"** was read as an approval too ([`vague-1`](outputs/vague-1.txt)).

The checks were tightened after v1 (marked in `eval.py`). That's fair only because it's disclosed:
otherwise it would be grading the test against the answer.

**Limits on these numbers.** v2 ran once per thread, because the free tier allows about 20 calls a day
and this whole evaluation used 18. One clean run doesn't show the language fix is stable. Eight threads
written by the same author are a smoke test, not a measurement.

### Still wrong or weak in v2

- **The notes vary from run to run.** "Check whether caption means the video text or the post caption"
  appeared in two of the three v1 sample runs. Useful notes come and go.
- **Vague feedback gets a confident reply.** For "make it more premium" the reply says the team will
  start (*"Changes par kaam shuru kar rahe hain!"*, "starting work on the changes") instead of asking for
  a reference reel ([`vague-2`](outputs/vague-2.txt)). The prompt allows this ("ask only if the editor
  can't start"), but an agency would probably rather ask.
- **Unseen media becomes a vague change.** Both v1 and v2 list "apply the changes in the omitted voice
  note" as a change for the editor ([`voice_note-2`](outputs/voice_note-2.txt)): not actionable, and it
  inflates the list. It belongs in flags only.

Blind spots that no test here covers:

- **Only the client's side is visible.** The sample has no agency messages, so Tuesday's "approved" could
  mean the original cut or a revised one sent on Monday night. The tool can't know, so it flags instead.
- **"Approved" is a judgment call.** "Baaki sab theek hai" approves everything else; "overall theek hai
  but it's not popping" doesn't. A wrong reading here produces false `[rule]` flags.
- **Voice notes, images and screenshots can't be read.** They get flagged, but a voice note may hold the
  most important change in the thread.
- **Quoted replies get lost.** A WhatsApp export drops which message a reply quoted, so "no, not this one"
  becomes ambiguous.
- **Who has the final say.** When two people disagree, the tool flags it; it doesn't know the client's
  hierarchy.
- **Anything outside the thread.** The brief, the approved script, an earlier version, a phone call. "Approved
  earlier" only means approved in this thread.
- **Same thread, different answer.** Model output varies between runs; the free tier allows too few
  calls to measure that properly.
- **The test threads were written by the same person who wrote the prompt.** They only catch the
  failures someone thought to look for. Real client threads will find others.
- **Parsing edge cases.** A continuation line starting with "[" starts a new message, and dotted dates
  (`14.12.26`) aren't recognised. A 503 from Gemini (common on the free tier) stops the run.
- **The checks are keyword-based.** They can't judge tone or whether the reply sounds right; that was read by hand.

## With another week

1. **Real threads as the eval.** 50+ anonymized client threads, labelled by account managers. Measure
   missed changes first: a change the editor never sees costs a whole extra revision round. False flags come second.
2. **Context beyond the thread.** Feed in the brief, the approved script and earlier versions, so
   "contradicts something approved earlier" covers what was actually approved.
3. **A real WhatsApp export parser.** Dates, media file names, edited and deleted messages, and quoted replies.
4. **Voice notes as messages.** Transcribe them (Gemini takes audio), so they become feedback instead of flags.
5. **Track each element across versions.** For example "logo size: approved in v2", so a later request can be
   checked against it.
6. **A review step before the editor.** The account manager ticks each change and flag; the reply is a
   draft, never sent automatically.
7. **The two-step pipeline for long threads**, with each message read once and cached.
8. **Variance on a paid key.** Run every thread several times; where runs disagree, show it as "unsure".
