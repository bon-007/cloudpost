"""
Command-line interface for cloudpost.

Usage:
    cloudpost setup          — Interactive first-time setup
    cloudpost send           — Send an email
    cloudpost test           — Send a test message to yourself
    cloudpost verify         — Check DNS records and config

    cloudpost fetch          — Pull new mail from IMAP
    cloudpost fetch --watch  — Poll continuously
    cloudpost inbox          — List inbox messages
    cloudpost read <id>      — Read a message
    cloudpost reply <id>     — Reply to a message

    cloudpost serve          — Start the HTTP API server
    cloudpost gateway        — Start the local SMTP gateway
"""

import argparse
import sys
import logging
import json
import textwrap
import dns.resolver

from . import __version__
from .config import Config
from .sender import Sender, SendError
from .mailbox import Mailbox
from .setup_helper import run_setup


# ── Send ─────────────────────────────────────────────────────────

def cmd_send(args, config):
    sender = Sender(config)

    body = args.body
    if not body:
        if not sys.stdin.isatty():
            body = sys.stdin.read()
        else:
            print("Enter message body (Ctrl-D to finish):")
            body = sys.stdin.read()

    if not body.strip():
        print("Error: empty message body", file=sys.stderr)
        return 1

    try:
        result = sender.send(
            to=args.to,
            subject=args.subject,
            body=body,
            from_addr=args.sender,
            reply_to=args.reply_to,
            mode=args.mode,
        )
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Sent via {result['mode']} mode through {result['mx']}")
        return 0
    except SendError as e:
        print(f"Send failed: {e}", file=sys.stderr)
        return 1


# ── Test ─────────────────────────────────────────────────────────

def cmd_test(args, config):
    sender = Sender(config)
    to = args.to or config.default_from

    print(f"Sending test message to {to}...")
    print(f"  From: {config.default_from}")
    print(f"  DKIM selector: {config.dkim_selector}")
    print(f"  Mode: relay (via Cloudflare MX)")
    print()

    try:
        result = sender.send(
            to=to,
            subject="cloudpost test message",
            body=(
                "This is a test message from cloudpost.\n\n"
                "If you're reading this, DKIM signing and delivery through\n"
                f"Cloudflare MX are working correctly for {config.domain}.\n\n"
                f"—cloudpost v{__version__}"
            ),
            mode="relay",
        )
        print(f"Delivered via {result['mx']}")
        print("Check the recipient's inbox (and spam folder) for the message.")
        return 0
    except SendError as e:
        print(f"Test failed: {e}", file=sys.stderr)
        return 1


# ── Verify ───────────────────────────────────────────────────────

def cmd_verify(args, config):
    errors = config.validate()
    if errors:
        print("Configuration errors:")
        for e in errors:
            print(f"  ✗ {e}")
        return 1

    print(f"Domain: {config.domain}")
    print(f"DKIM selector: {config.dkim_selector}")
    print(f"Default from: {config.default_from}")
    print()

    all_ok = True

    # DKIM
    dkim_name = f"{config.dkim_selector}._domainkey.{config.domain}"
    print(f"DKIM ({dkim_name})...")
    try:
        answers = dns.resolver.resolve(dkim_name, "TXT")
        txt = [b"".join(r.strings).decode() for r in answers]
        if any("v=DKIM1" in v for v in txt):
            print("  ✓ DKIM record found")
        else:
            print("  ✗ TXT exists but not a DKIM record")
            all_ok = False
    except Exception as e:
        print(f"  ✗ {e}")
        all_ok = False

    # SPF
    print(f"SPF ({config.domain})...")
    try:
        answers = dns.resolver.resolve(config.domain, "TXT")
        txt = [b"".join(r.strings).decode() for r in answers]
        spf = [v for v in txt if v.startswith("v=spf1")]
        if spf:
            print(f"  ✓ {spf[0][:70]}")
        else:
            print("  ✗ No SPF record")
            all_ok = False
    except Exception as e:
        print(f"  ? {e}")

    # MX
    print(f"MX ({config.domain})...")
    try:
        answers = dns.resolver.resolve(config.domain, "MX")
        for r in sorted(answers, key=lambda r: r.preference):
            cf = " (Cloudflare)" if "cloudflare" in str(r.exchange) else ""
            print(f"  ✓ {r.preference} {r.exchange}{cf}")
    except Exception as e:
        print(f"  ? {e}")

    # DKIM key
    print("DKIM private key...")
    try:
        key = config.dkim_private_key()
        if b"PRIVATE KEY" in key:
            print("  ✓ Readable")
        else:
            print("  ✗ Not a PEM private key")
            all_ok = False
    except Exception as e:
        print(f"  ✗ {e}")
        all_ok = False

    # IMAP (if configured)
    if config.imap_host:
        print(f"IMAP ({config.imap_host})...")
        try:
            import imaplib
            if config.imap_ssl:
                conn = imaplib.IMAP4_SSL(config.imap_host, config.imap_port)
            else:
                conn = imaplib.IMAP4(config.imap_host, config.imap_port)
            conn.login(config.imap_username, config.imap_password)
            status, data = conn.select(config.imap_folder, readonly=True)
            count = int(data[0])
            conn.close()
            conn.logout()
            print(f"  ✓ Connected, {count} messages in {config.imap_folder}")
        except Exception as e:
            print(f"  ✗ {e}")
            all_ok = False

    print()
    if all_ok:
        print("All checks passed.")
    else:
        print("Some checks failed.")
    return 0 if all_ok else 1


# ── Fetch ────────────────────────────────────────────────────────

def cmd_fetch(args, config):
    errors = config.validate_imap()
    if errors:
        print("IMAP not configured:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        print("\nAdd imap_host, imap_username, imap_password to cloudpost.yaml",
              file=sys.stderr)
        return 1

    from .fetcher import Fetcher, FetchError

    fetcher = Fetcher(
        host=config.imap_host,
        port=config.imap_port,
        ssl=config.imap_ssl,
        username=config.imap_username,
        password=config.imap_password,
        folder=config.imap_folder,
        mailbox_path=config.maildir,
        filter_domain=config.domain,
        delete_after_fetch=config.imap_delete_after_fetch,
        mark_read=config.imap_mark_read,
    )

    if args.watch:
        try:
            fetcher.watch(interval=config.imap_poll_interval)
        except KeyboardInterrupt:
            print("\nStopped.")
        return 0
    else:
        try:
            count = fetcher.fetch_new()
            print(f"{count} new message(s)")
            return 0
        except FetchError as e:
            print(f"Fetch failed: {e}", file=sys.stderr)
            return 1


# ── Inbox ────────────────────────────────────────────────────────

def cmd_inbox(args, config):
    mbox = Mailbox(config.maildir)
    folder = args.folder or "inbox"
    messages = mbox.list_messages(folder=folder, limit=args.limit)
    counts = mbox.count(folder=folder)

    if not messages:
        print(f"No messages in {folder}.")
        return 0

    print(f"{folder}: {counts['total']} total, {counts['unread']} unread")
    print()

    for msg in messages:
        flag = " " if msg.read else "*"
        # Truncate fields for terminal display
        from_short = msg.from_addr[:30]
        subj_short = msg.subject[:50]
        date_short = msg.date[:22] if msg.date else ""
        print(f" {flag} {msg.key[:12]:12s}  {date_short:22s}  {from_short:30s}  {subj_short}")

    return 0


# ── Read ─────────────────────────────────────────────────────────

def cmd_read(args, config):
    mbox = Mailbox(config.maildir)
    folder = args.folder or "inbox"

    # Allow partial key match
    target = args.id
    all_messages = mbox.list_messages(folder=folder, limit=9999)
    match = None
    for m in all_messages:
        if m.key == target or m.key.startswith(target):
            match = m
            break

    if not match:
        print(f"Message not found: {target}", file=sys.stderr)
        return 1

    msg = mbox.get_message(match.key, folder=folder)
    if not msg:
        print(f"Could not read message: {target}", file=sys.stderr)
        return 1

    print(f"From:    {msg.from_addr}")
    print(f"To:      {msg.to}")
    print(f"Date:    {msg.date}")
    print(f"Subject: {msg.subject}")
    print(f"Key:     {msg.key}")
    print("─" * 60)
    print()

    body = msg.body or "(no plain text body)"
    # Wrap long lines for terminal
    for line in body.splitlines():
        if len(line) > 80:
            print(textwrap.fill(line, width=78))
        else:
            print(line)

    return 0


# ── Reply ────────────────────────────────────────────────────────

def cmd_reply(args, config):
    mbox = Mailbox(config.maildir)
    folder = args.folder or "inbox"

    # Find the message
    target = args.id
    all_messages = mbox.list_messages(folder=folder, limit=9999)
    original = None
    for m in all_messages:
        if m.key == target or m.key.startswith(target):
            original = m
            break

    if not original:
        print(f"Message not found: {target}", file=sys.stderr)
        return 1

    # Determine reply-to address
    reply_addr = original.raw.get("Reply-To") or original.from_addr
    subject = original.subject
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    print(f"Replying to: {reply_addr}")
    print(f"Subject: {subject}")
    print()

    # Get reply body
    body = args.body
    if not body:
        if not sys.stdin.isatty():
            body = sys.stdin.read()
        else:
            print("Enter reply (Ctrl-D to finish):")
            body = sys.stdin.read()

    if not body.strip():
        print("Empty reply, not sending.", file=sys.stderr)
        return 1

    # Quote original
    quoted = "\n".join(f"> {line}" for line in (original.body or "").splitlines()[:20])
    full_body = f"{body.rstrip()}\n\nOn {original.date}, {original.from_addr} wrote:\n{quoted}"

    sender = Sender(config)
    try:
        result = sender.send(
            to=reply_addr,
            subject=subject,
            body=full_body,
            mode="auto",
        )
        print(f"Sent via {result['mode']} through {result['mx']}")

        # Archive
        from email.mime.text import MIMEText
        reply_msg = MIMEText(full_body)
        reply_msg["From"] = config.default_from
        reply_msg["To"] = reply_addr
        reply_msg["Subject"] = subject
        mbox.store_sent(reply_msg.as_bytes())

        return 0
    except SendError as e:
        print(f"Send failed: {e}", file=sys.stderr)
        return 1


# ── Serve / Gateway ──────────────────────────────────────────────

def cmd_serve(args, config):
    from .api import create_app

    print(f"cloudpost HTTP API v{__version__}")
    print(f"Listening on {config.api_host}:{config.api_port}")
    print(f"Domain: {config.domain}")
    print()

    try:
        from werkzeug.serving import run_simple
        app = create_app(config)
        run_simple(config.api_host, config.api_port, app, use_reloader=False)
    except ImportError:
        from http.server import HTTPServer
        from .api import CloudpostHandler
        CloudpostHandler.config = config
        CloudpostHandler.sender = Sender(config)
        server = HTTPServer((config.api_host, config.api_port), CloudpostHandler)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        server.server_close()


def cmd_gateway(args, config):
    from .gateway import run_gateway
    run_gateway(config, host=args.host, port=args.port)


# ── Main ─────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        prog="cloudpost",
        description=(
            "Local mail server for Cloudflare Email Routing domains. "
            "Send and receive as your own domain from any machine."
        ),
    )
    parser.add_argument("-V", "--version", action="version",
                        version=f"cloudpost {__version__}")
    parser.add_argument("-c", "--config", help="Config file path", default=None)
    parser.add_argument("-v", "--verbose", action="store_true")

    sub = parser.add_subparsers(dest="command")

    # setup
    sub.add_parser("setup", help="Interactive first-time setup")

    # send
    p = sub.add_parser("send", help="Send an email")
    p.add_argument("to")
    p.add_argument("subject")
    p.add_argument("body", nargs="?")
    p.add_argument("-f", "--from", dest="sender")
    p.add_argument("-r", "--reply-to")
    p.add_argument("-m", "--mode", choices=["auto", "relay", "direct"], default="auto")
    p.add_argument("--json", action="store_true")

    # test
    p = sub.add_parser("test", help="Send a test message")
    p.add_argument("to", nargs="?")

    # verify
    sub.add_parser("verify", help="Check DNS and config")

    # fetch
    p = sub.add_parser("fetch", help="Pull mail from IMAP")
    p.add_argument("-w", "--watch", action="store_true",
                   help="Poll continuously")

    # inbox
    p = sub.add_parser("inbox", help="List messages")
    p.add_argument("-f", "--folder", default="inbox")
    p.add_argument("-n", "--limit", type=int, default=25)

    # read
    p = sub.add_parser("read", help="Read a message")
    p.add_argument("id", help="Message key (or prefix)")
    p.add_argument("-f", "--folder", default="inbox")

    # reply
    p = sub.add_parser("reply", help="Reply to a message")
    p.add_argument("id", help="Message key (or prefix)")
    p.add_argument("body", nargs="?")
    p.add_argument("-f", "--folder", default="inbox")

    # sent
    p = sub.add_parser("sent", help="List sent messages")
    p.add_argument("-n", "--limit", type=int, default=25)

    # serve
    sub.add_parser("serve", help="Start HTTP API server")

    # gateway
    p = sub.add_parser("gateway", help="Start local SMTP gateway")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)

    args = parser.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG, format="%(name)s: %(message)s")
    else:
        logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.command == "setup":
        run_setup()
        return

    if not args.command:
        parser.print_help()
        return

    config = Config.load(args.config)

    if args.command == "sent":
        args.folder = "sent"
        args.limit = args.limit
        return cmd_inbox(args, config)

    dispatch = {
        "send": cmd_send,
        "test": cmd_test,
        "verify": cmd_verify,
        "fetch": cmd_fetch,
        "inbox": cmd_inbox,
        "read": cmd_read,
        "reply": cmd_reply,
        "serve": cmd_serve,
        "gateway": cmd_gateway,
    }

    fn = dispatch.get(args.command)
    if fn:
        errors = config.validate()
        if errors and args.command not in ("verify",):
            print("Config errors:", file=sys.stderr)
            for e in errors:
                print(f"  - {e}", file=sys.stderr)
            print("\nRun 'cloudpost setup' first.", file=sys.stderr)
            sys.exit(1)
        sys.exit(fn(args, config) or 0)


if __name__ == "__main__":
    main()
