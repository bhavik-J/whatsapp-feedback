"""WhatsApp bot: collects each client's feedback, and after QUIET seconds of silence sends the
account manager the change list, flags and a draft reply. The manager answers "send" to forward
the draft to the client. Nothing reaches a client without that "send".

Run:  python bot.py     (needs the WHATSAPP_* and MANAGER_NUMBER settings in .env; see README)
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from feedback import analyze, load_env, render

GRAPH = "https://graph.facebook.com/v27.0"
QUIET = 600  # seconds a client must be silent before their thread is processed
LIMIT = 4096  # WhatsApp's max characters per text message


class Inbox:
    """Every client's thread so far. shortcut: kept in memory, lost on restart; use a file or DB for real use."""

    def __init__(self):
        self.threads, self.last, self.pending = {}, {}, set()
        self.draft = None  # (client, reply) waiting for "send". shortcut: only the latest draft is kept
        self.lock = threading.Lock()

    def add(self, sender, line, now):
        with self.lock:
            self.threads.setdefault(sender, []).append(line)
            self.last[sender] = now
            self.pending.add(sender)

    def due(self, now):
        with self.lock:
            return [s for s in self.pending if now - self.last[s] >= QUIET]


def signed(body: bytes, header: str, secret: str) -> bool:
    """Meta signs every webhook with the app secret; reject anything else (anyone can POST to a public URL)."""
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


def handshake(params: dict, verify_token: str) -> tuple[int, str]:
    if params.get("hub.mode") == ["subscribe"] and params.get("hub.verify_token") == [verify_token]:
        return 200, params.get("hub.challenge", [""])[0]
    return 403, "forbidden"


def incoming(payload: dict) -> list[tuple[str, str]]:
    """(sender, thread line) for each incoming message, in the "[Mon 10:02] Name: text" form parse_thread reads."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name", "Client") for c in value.get("contacts", [])}
            for m in value.get("messages", []):  # status updates arrive in "statuses" and are skipped
                sender = m.get("from") or m.get("from_user_id", "unknown")
                when = datetime.fromtimestamp(int(m.get("timestamp", time.time()))).strftime("%a %H:%M")
                # voice notes, images etc.: the existing MEDIA rule flags "<Media omitted>" for a person to check
                text = m["text"]["body"] if m.get("type") == "text" else f"<Media omitted> ({m.get('type')})"
                out.append((sender, f"[{when}] {names.get(sender, 'Client')}: {text}"))
    return out


def chunks(text: str, size: int = LIMIT - 96) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


def send_text(to: str, body: str) -> None:
    req = urllib.request.Request(
        f"{GRAPH}/{os.environ['WHATSAPP_PHONE_ID']}/messages", method="POST",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}", "Content-Type": "application/json"},
        data=json.dumps({"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
                         "type": "text", "text": {"body": body}}).encode())
    urllib.request.urlopen(req, timeout=30).read()


def process(inbox: Inbox, client: str, manager: str) -> None:
    """Run the whole thread so far (later feedback can contradict earlier), send the result to the manager."""
    with inbox.lock:
        text = "\n".join(inbox.threads[client])
        inbox.pending.discard(client)
    try:
        msgs, result, warnings = analyze(text)
    except SystemExit as e:  # quota, missing key, blocked answer: tell the manager instead of failing silently
        send_text(manager, f"Couldn't process +{client}: {e}")
        return
    inbox.draft = (client, result.reply)
    summary = f"Feedback from +{client}\n\n{render(msgs, result, warnings)}\n\nReply \"send\" to send the draft reply."
    for part in chunks(summary):
        send_text(manager, part)


def command(inbox: Inbox, text: str, manager: str) -> None:
    if text.strip().lower() == "send":
        if inbox.draft:
            client, reply = inbox.draft
            send_text(client, reply)
            inbox.draft = None
            send_text(manager, f"Sent to +{client}.")
        else:
            send_text(manager, "No draft waiting.")


def main() -> None:
    load_env()
    env = {k: os.environ[k] for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID", "WHATSAPP_VERIFY_TOKEN",
                                      "WHATSAPP_APP_SECRET", "MANAGER_NUMBER")}
    inbox = Inbox()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = handshake(parse_qs(urlparse(self.path).query), env["WHATSAPP_VERIFY_TOKEN"])
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body.encode())

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if not signed(body, self.headers.get("X-Hub-Signature-256"), env["WHATSAPP_APP_SECRET"]):
                self.send_response(403)
                self.end_headers()
                return
            self.send_response(200)  # answer fast; Meta retries slow or failed deliveries
            self.end_headers()
            for sender, line in incoming(json.loads(body)):
                if sender == env["MANAGER_NUMBER"]:
                    command(inbox, line.split(": ", 1)[-1], env["MANAGER_NUMBER"])
                else:
                    inbox.add(sender, line, now=time.time())

    def worker():
        while True:
            for client in inbox.due(now=time.time()):
                try:
                    process(inbox, client, env["MANAGER_NUMBER"])
                except Exception as e:  # e.g. expired token: log it and keep serving other clients
                    print(f"failed to process +{client}: {e}", flush=True)
            time.sleep(30)

    threading.Thread(target=worker, daemon=True).start()
    print("Listening on http://localhost:8000 (expose it with: ngrok http 8000)")
    ThreadingHTTPServer(("", 8000), Handler).serve_forever()


if __name__ == "__main__":
    main()
