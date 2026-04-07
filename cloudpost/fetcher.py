"""
IMAP mail fetcher.

The inbound half of cloudpost. Connects to wherever Cloudflare
Email Routing forwards your mail (Gmail, Google Workspace, Fastmail,
anything with IMAP), pulls down messages, stores them in local Maildir.

This is fetchmail for the Cloudflare age. The idea is the same as
it was in 1996: your MX accepts mail for you, forwards it to a
mailbox you can reach, and a local process pulls it down so you
can read it with whatever you want.

Runs as a one-shot (cloudpost fetch) or as a polling daemon
(cloudpost fetch --watch).
"""

import imaplib
import email
import logging
import time
import hashlib
from typing import List, Optional, Set

from .mailbox import Mailbox

logger = logging.getLogger("cloudpost.fetcher")


class FetchError(Exception):
    pass


class Fetcher:
    """Pull mail from a remote IMAP server into local Maildir."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        mailbox_path: str,
        port: int = 993,
        ssl: bool = True,
        folder: str = "INBOX",
        filter_domain: Optional[str] = None,
        delete_after_fetch: bool = False,
        mark_read: bool = True,
    ):
        self.host = host
        self.port = port
        self.ssl = ssl
        self.username = username
        self.password = password
        self.remote_folder = folder
        self.filter_domain = filter_domain
        self.delete_after_fetch = delete_after_fetch
        self.mark_read = mark_read
        self.local = Mailbox(mailbox_path)

        # Track message IDs we've already fetched
        self._seen_file = f"{mailbox_path}/.fetched_ids"
        self._seen_ids = self._load_seen()

    def _load_seen(self) -> Set[str]:
        """Load set of already-fetched Message-IDs."""
        try:
            with open(self._seen_file, "r") as f:
                return set(line.strip() for line in f if line.strip())
        except FileNotFoundError:
            return set()

    def _save_seen(self):
        with open(self._seen_file, "w") as f:
            for mid in self._seen_ids:
                f.write(mid + "\n")

    def _message_id(self, raw: bytes) -> str:
        """Extract Message-ID or generate one from content hash."""
        msg = email.message_from_bytes(raw)
        mid = msg.get("Message-ID", "")
        if mid:
            return mid.strip()
        # Fallback: hash the content
        return hashlib.sha256(raw).hexdigest()[:32]

    def _connect(self) -> imaplib.IMAP4_SSL:
        """Connect and authenticate."""
        try:
            if self.ssl:
                conn = imaplib.IMAP4_SSL(self.host, self.port)
            else:
                conn = imaplib.IMAP4(self.host, self.port)
            conn.login(self.username, self.password)
            return conn
        except imaplib.IMAP4.error as e:
            raise FetchError(f"IMAP login failed: {e}")
        except Exception as e:
            raise FetchError(f"Cannot connect to {self.host}:{self.port}: {e}")

    def fetch_new(self) -> int:
        """
        Fetch new messages from the remote server.
        Returns number of new messages fetched.
        """
        conn = self._connect()
        try:
            status, data = conn.select(self.remote_folder, readonly=not self.mark_read)
            if status != "OK":
                raise FetchError(f"Cannot select folder {self.remote_folder}: {data}")

            # Search for unseen messages (or all, then filter by seen IDs)
            status, msg_nums = conn.search(None, "UNSEEN")
            if status != "OK":
                # Fall back to ALL and filter locally
                status, msg_nums = conn.search(None, "ALL")
                if status != "OK":
                    raise FetchError(f"IMAP search failed: {msg_nums}")

            nums = msg_nums[0].split()
            if not nums:
                logger.info("No new messages")
                return 0

            fetched = 0
            for num in nums:
                try:
                    status, data = conn.fetch(num, "(RFC822)")
                    if status != "OK":
                        continue

                    raw = data[0][1]
                    mid = self._message_id(raw)

                    if mid in self._seen_ids:
                        continue

                    # Optional: filter by domain
                    if self.filter_domain:
                        msg = email.message_from_bytes(raw)
                        to_addrs = msg.get_all("To", []) + msg.get_all("Cc", [])
                        to_str = " ".join(str(a) for a in to_addrs)
                        if self.filter_domain not in to_str:
                            # Also check X-Original-To, Delivered-To
                            orig = msg.get("X-Original-To", "")
                            delivered = msg.get("Delivered-To", "")
                            if (self.filter_domain not in orig and
                                    self.filter_domain not in delivered):
                                continue

                    # Store locally
                    self.local.store(raw, folder="inbox")
                    self._seen_ids.add(mid)
                    fetched += 1

                    # Mark as read on server
                    if self.mark_read:
                        conn.store(num, "+FLAGS", "\\Seen")

                    # Delete from server if configured
                    if self.delete_after_fetch:
                        conn.store(num, "+FLAGS", "\\Deleted")

                    parsed = email.message_from_bytes(raw)
                    logger.info(
                        f"Fetched: {parsed.get('From', '?')} — "
                        f"{parsed.get('Subject', '(no subject)')}"
                    )

                except Exception as e:
                    logger.error(f"Error fetching message {num}: {e}")
                    continue

            if self.delete_after_fetch:
                conn.expunge()

            self._save_seen()
            logger.info(f"Fetched {fetched} new message(s)")
            return fetched

        finally:
            try:
                conn.close()
                conn.logout()
            except Exception:
                pass

    def watch(self, interval: int = 60):
        """Poll for new messages at the given interval (seconds)."""
        logger.info(
            f"Watching {self.username}@{self.host} every {interval}s "
            f"(Ctrl-C to stop)"
        )
        while True:
            try:
                count = self.fetch_new()
                if count:
                    print(f"  {count} new message(s)")
            except FetchError as e:
                logger.error(f"Fetch error: {e}")
            except Exception as e:
                logger.error(f"Unexpected error: {e}")
            time.sleep(interval)
