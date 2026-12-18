import hashlib
import hmac

import bot
from feedback import MEDIA, Result, parse_thread


def text_payload(sender, body, ts="1765779720", name="Client", kind="text"):
    msg = {"from": sender, "id": "wamid.x", "timestamp": ts, "type": kind}
    if kind == "text":
        msg["text"] = {"body": body}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "contacts": [{"profile": {"name": name}, "wa_id": sender}], "messages": [msg]}}]}]}


def test_signature():
    body = b'{"a":1}'
    good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert bot.signed(body, good, "secret")
    assert not bot.signed(body, "sha256=00", "secret")
    assert not bot.signed(body, "", "secret")


def test_handshake():
    ok = {"hub.mode": ["subscribe"], "hub.verify_token": ["tok"], "hub.challenge": ["123"]}
    assert bot.handshake(ok, "tok") == (200, "123")
    assert bot.handshake({**ok, "hub.verify_token": ["bad"]}, "tok")[0] == 403


def test_text_message_becomes_thread_line():
    [(sender, line)] = bot.incoming(text_payload("919800000001", "logo thoda bada karo", name="Priya"))
    assert sender == "919800000001"
    assert line.endswith("] Priya: logo thoda bada karo")
    assert parse_thread(line) == [line]  # the existing parser sees it as one message


def test_voice_note_becomes_media_placeholder():
    [(_, line)] = bot.incoming(text_payload("919800000001", None, kind="audio"))
    assert MEDIA.search(line)


def test_status_updates_ignored():
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.x", "status": "read"}]}}]}]}
    assert bot.incoming(payload) == []


def test_due_only_after_quiet_period():
    inbox = bot.Inbox()
    inbox.add("c1", "[Mon 10:02] C: hi", now=1000)
    assert inbox.due(now=1000 + bot.QUIET - 1) == []
    assert inbox.due(now=1000 + bot.QUIET) == ["c1"]


def test_process_sends_summary_to_manager_and_keeps_draft(monkeypatch):
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda to, body: sent.append((to, body)))
    monkeypatch.setattr(bot, "analyze", lambda text: (["m"], Result(messages=[], changes=[], flags=[], reply="Hi!"), []))
    monkeypatch.setattr(bot, "render", lambda msgs, result, warnings: "CHANGES FOR EDITOR")
    inbox = bot.Inbox()
    inbox.add("c1", "[Mon 10:02] C: hi", now=0)
    bot.process(inbox, "c1", manager="m1")
    assert sent and sent[0][0] == "m1" and "CHANGES FOR EDITOR" in sent[0][1]
    assert inbox.draft == ("c1", "Hi!") and inbox.due(now=10**9) == []


def test_manager_send_forwards_draft(monkeypatch):
    sent = []
    monkeypatch.setattr(bot, "send_text", lambda to, body: sent.append((to, body)))
    inbox = bot.Inbox()
    inbox.draft = ("c1", "Hi!")
    bot.command(inbox, "send", manager="m1")
    assert ("c1", "Hi!") in sent and inbox.draft is None


def test_long_summary_split_under_whatsapp_limit():
    assert all(len(p) <= 4096 for p in bot.chunks("x" * 9000))
    assert "".join(bot.chunks("x" * 9000)) == "x" * 9000
