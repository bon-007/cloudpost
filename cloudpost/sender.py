"""
The heart of cloudpost: DKIM-signed email delivery through Cloudflare MX.

The insight that makes this work:

Cloudflare Email Routing accepts inbound mail for your domain and forwards
it to configured destinations. When you send a DKIM-signed email TO your
own domain's Cloudflare MX, Cloudflare verifies the signature, accepts
the message, and forwards it according to your routing rules.

For external recipients, cloudpost delivers directly to the recipient's
MX server. This requires proper DNS setup (SPF + DKIM) and ideally a
host with a static IP and clean reputation.

Three delivery modes:
  1. "relay" — Send to your own domain via Cloudflare MX, let routing
     rules forward to the real destination. Works from any IP because
     Cloudflare trusts the DKIM signature. Limited to addresses that
     route through your domain.

  2. "direct" — Deliver straight to the recipient's MX server. Requires
     your sending IP to be in SPF and have decent reputation. Works for
     any recipient on the internet.

  3. "smarthost" — Send through an authenticated SMTP relay (your own
     VPS, Google Workspace, SendGrid, etc.). The message is still
     DKIM-signed by cloudpost, but handed to a server with a clean IP
     for final delivery. Works for any recipient from any IP. This is
     the general solution for datacenter/cloud IPs blocked by Spamhaus.
"""

import smtplib
import dkim
import dns.resolver
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate, make_msgid
from typing import Optional

from .config import Config

logger = logging.getLogger("cloudpost")


class SendError(Exception):
    """Raised when email delivery fails."""
    pass


class Sender:
    def __init__(self, config: Config):
        self.config = config
        self._dkim_key = None

    @property
    def dkim_key(self) -> bytes:
        if self._dkim_key is None:
            self._dkim_key = self.config.dkim_private_key()
        return self._dkim_key

    def send(
        self,
        to: str,
        subject: str,
        body: str,
        from_addr: Optional[str] = None,
        reply_to: Optional[str] = None,
        html: Optional[str] = None,
        mode: str = "auto",
    ) -> dict:
        """
        Send a DKIM-signed email.

        Args:
            to: Recipient address
            subject: Email subject
            body: Plain text body
            from_addr: Sender address (defaults to config.default_from)
            reply_to: Reply-To address (defaults to from_addr)
            html: Optional HTML body (creates multipart message)
            mode: Delivery mode — "relay" (via Cloudflare MX), "direct"
                  (to recipient MX), or "auto" (relay if recipient is on
                  our domain, direct otherwise)

        Returns:
            dict with delivery details
        """
        from_addr = from_addr or self.config.default_from
        reply_to = reply_to or from_addr

        # Build the message
        if html:
            msg = MIMEMultipart("alternative")
            msg.attach(MIMEText(body, "plain"))
            msg.attach(MIMEText(html, "html"))
        else:
            msg = MIMEText(body, "plain")

        msg["From"] = from_addr
        msg["To"] = to
        msg["Subject"] = subject
        msg["Reply-To"] = reply_to
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=self.config.domain)
        msg["X-Mailer"] = f"cloudpost/{__import__('cloudpost').__version__}"

        # Sign with DKIM
        msg_bytes = msg.as_bytes()
        try:
            sig = dkim.sign(
                message=msg_bytes,
                selector=self.config.dkim_selector.encode(),
                domain=self.config.domain.encode(),
                privkey=self.dkim_key,
                include_headers=[
                    b"From", b"To", b"Subject", b"Date",
                    b"Reply-To", b"Message-ID",
                ],
            )
        except Exception as e:
            raise SendError(f"DKIM signing failed: {e}")

        signed_msg = sig + msg_bytes

        # Determine delivery mode
        if mode == "auto":
            recipient_domain = to.split("@")[1]
            if recipient_domain == self.config.domain:
                mode = "relay"
            elif self.config.smarthost_host:
                mode = "smarthost"
            else:
                mode = "direct"

        # Deliver
        if mode == "relay":
            return self._deliver_relay(from_addr, to, signed_msg)
        elif mode == "smarthost":
            return self._deliver_smarthost(from_addr, to, signed_msg)
        else:
            return self._deliver_direct(from_addr, to, signed_msg)

    def _deliver_relay(self, from_addr: str, to: str, signed_msg: bytes) -> dict:
        """Deliver via Cloudflare MX relay."""
        last_error = None
        for mx_server in self.config.mx_servers:
            try:
                logger.info(f"Relay delivery via {mx_server}: {from_addr} -> {to}")
                smtp = smtplib.SMTP(mx_server, self.config.mx_port, timeout=30)
                smtp.ehlo(self.config.ehlo_domain)
                result = smtp.sendmail(from_addr, to, signed_msg)
                smtp.quit()
                logger.info(f"Delivered successfully via {mx_server}")
                return {
                    "status": "sent",
                    "mode": "relay",
                    "mx": mx_server,
                    "from": from_addr,
                    "to": to,
                    "smtp_result": str(result),
                }
            except Exception as e:
                last_error = e
                logger.warning(f"Failed via {mx_server}: {e}")
                continue

        raise SendError(f"All MX servers failed. Last error: {last_error}")

    def _deliver_smarthost(self, from_addr: str, to: str, signed_msg: bytes) -> dict:
        """Deliver via authenticated SMTP smarthost relay."""
        host = self.config.smarthost_host
        port = self.config.smarthost_port
        tls_mode = self.config.smarthost_tls

        logger.info(
            f"Smarthost delivery via {host}:{port}: {from_addr} -> {to}"
        )

        try:
            if tls_mode == "ssl":
                smtp = smtplib.SMTP_SSL(host, port, timeout=30)
            else:
                smtp = smtplib.SMTP(host, port, timeout=30)

            smtp.ehlo(self.config.ehlo_domain)

            if tls_mode == "starttls":
                smtp.starttls()
                smtp.ehlo(self.config.ehlo_domain)

            if self.config.smarthost_username:
                smtp.login(
                    self.config.smarthost_username,
                    self.config.smarthost_password,
                )

            result = smtp.sendmail(from_addr, to, signed_msg)
            smtp.quit()

            logger.info(f"Delivered successfully via smarthost {host}")
            return {
                "status": "sent",
                "mode": "smarthost",
                "host": host,
                "from": from_addr,
                "to": to,
                "smtp_result": str(result),
            }
        except Exception as e:
            raise SendError(f"Smarthost delivery via {host} failed: {e}")

    def _deliver_direct(self, from_addr: str, to: str, signed_msg: bytes) -> dict:
        """Deliver directly to the recipient's MX server."""
        recipient_domain = to.split("@")[1]

        # Look up MX records
        try:
            mx_records = dns.resolver.resolve(recipient_domain, "MX")
            mx_hosts = sorted(
                [(r.preference, str(r.exchange).rstrip(".")) for r in mx_records]
            )
        except Exception as e:
            raise SendError(f"MX lookup failed for {recipient_domain}: {e}")

        if not mx_hosts:
            raise SendError(f"No MX records found for {recipient_domain}")

        last_error = None
        for priority, mx_host in mx_hosts:
            try:
                logger.info(
                    f"Direct delivery via {mx_host} (pri {priority}): "
                    f"{from_addr} -> {to}"
                )
                smtp = smtplib.SMTP(mx_host, 25, timeout=30)
                smtp.ehlo(self.config.ehlo_domain)
                # Try STARTTLS if available
                try:
                    smtp.starttls()
                    smtp.ehlo(self.config.ehlo_domain)
                except smtplib.SMTPNotSupportedError:
                    pass  # Server doesn't support STARTTLS, continue unencrypted
                result = smtp.sendmail(from_addr, to, signed_msg)
                smtp.quit()
                logger.info(f"Delivered successfully via {mx_host}")
                return {
                    "status": "sent",
                    "mode": "direct",
                    "mx": mx_host,
                    "from": from_addr,
                    "to": to,
                    "smtp_result": str(result),
                }
            except Exception as e:
                last_error = e
                logger.warning(f"Failed via {mx_host}: {e}")
                continue

        raise SendError(
            f"All MX servers for {recipient_domain} failed. "
            f"Last error: {last_error}"
        )
