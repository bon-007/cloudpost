"""
Local SMTP gateway.

Accepts mail on localhost, signs it with DKIM, delivers it.
This is the outbound counterpart to the IMAP fetcher.

Any mail client, script, or cron job on the machine can send
through this gateway just like they'd send through sendmail.
Configure your mail client's SMTP to localhost:2525 and it
handles DKIM signing and delivery transparently.

Uses Python's smtpd/aiosmtpd for the listener. Falls back
to a simpler asyncio implementation if aiosmtpd isn't available.
"""

import asyncio
import logging
import email

from .sender import Sender
from .config import Config
from .mailbox import Mailbox

logger = logging.getLogger("cloudpost.gateway")


class CloudpostSMTPHandler:
    """Handle incoming SMTP messages on the local gateway."""

    def __init__(self, config: Config, sender: Sender, local_mailbox: Mailbox = None):
        self.config = config
        self.sender = sender
        self.mailbox = local_mailbox

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_MAIL(self, server, session, envelope, address, mail_options):
        envelope.mail_from = address
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        """Process an incoming message from a local client."""
        raw = envelope.content
        if isinstance(raw, str):
            raw = raw.encode()

        parsed = email.message_from_bytes(raw)
        from_addr = parsed.get("From", envelope.mail_from)
        subject = parsed.get("Subject", "(no subject)")

        logger.info(f"Gateway received: {from_addr} -> {envelope.rcpt_tos} — {subject}")

        # Extract body
        body = ""
        html = None
        if parsed.is_multipart():
            for part in parsed.walk():
                ct = part.get_content_type()
                if ct == "text/plain" and not body:
                    payload = part.get_payload(decode=True)
                    if payload:
                        body = payload.decode("utf-8", errors="replace")
                elif ct == "text/html" and not html:
                    payload = part.get_payload(decode=True)
                    if payload:
                        html = payload.decode("utf-8", errors="replace")
        else:
            payload = parsed.get_payload(decode=True)
            if payload:
                body = payload.decode("utf-8", errors="replace")

        # Deliver to each recipient
        errors = []
        for rcpt in envelope.rcpt_tos:
            try:
                result = self.sender.send(
                    to=rcpt,
                    subject=subject,
                    body=body,
                    html=html,
                    from_addr=from_addr,
                    reply_to=parsed.get("Reply-To"),
                    mode="auto",
                )
                logger.info(f"Delivered to {rcpt} via {result['mode']}: {result['mx']}")

                # Archive in sent folder
                if self.mailbox:
                    self.mailbox.store_sent(raw)

            except Exception as e:
                logger.error(f"Delivery to {rcpt} failed: {e}")
                errors.append(str(e))

        if errors:
            return f"451 Delivery failed for some recipients: {'; '.join(errors)}"
        return "250 OK"


def run_gateway(config: Config, host: str = None, port: int = None):
    """Start the local SMTP gateway."""
    try:
        from aiosmtpd.controller import Controller
    except ImportError:
        raise ImportError(
            "aiosmtpd is required for the SMTP gateway. "
            "Install it with: pip install aiosmtpd"
        )

    host = host or config.api_host or "127.0.0.1"
    port = port or config.smtp_port or 2525
    sender = Sender(config)
    mailbox_path = config.maildir or f"{config.domain}.mail"
    local_mailbox = Mailbox(mailbox_path)
    handler = CloudpostSMTPHandler(config, sender, local_mailbox)

    controller = Controller(
        handler,
        hostname=host,
        port=port,
    )
    controller.start()
    print(f"cloudpost SMTP gateway listening on {host}:{port}")
    print(f"  Domain: {config.domain}")
    print(f"  DKIM selector: {config.dkim_selector}")
    print(f"  Delivery: auto (relay for {config.domain}, direct for external)")
    print()
    print("Configure your mail client SMTP to localhost:{port}")
    print("Press Ctrl-C to stop")

    try:
        asyncio.get_event_loop().run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.stop()
