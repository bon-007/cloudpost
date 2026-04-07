"""
Local Maildir storage.

Standard Maildir format — readable by mutt, NeoMutt, Thunderbird,
or anything else that speaks Maildir. One directory per folder,
one file per message.
"""

import mailbox
import email
import email.policy
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional


@dataclass
class Message:
    """A parsed email message with its Maildir key."""
    key: str
    from_addr: str
    to: str
    subject: str
    date: str
    body: str
    html: Optional[str]
    raw: email.message.EmailMessage
    read: bool

    @classmethod
    def from_maildir_message(cls, key: str, msg: mailbox.MaildirMessage):
        parsed = email.message_from_bytes(
            msg.as_bytes(),
            policy=email.policy.default,
        )

        body = ""
        html = None
        if parsed.is_multipart():
            for part in parsed.walk():
                ct = part.get_content_type()
                if ct == "text/plain" and not body:
                    body = part.get_content()
                elif ct == "text/html" and not html:
                    html = part.get_content()
        else:
            ct = parsed.get_content_type()
            content = parsed.get_content()
            if ct == "text/html":
                html = content
            else:
                body = content

        return cls(
            key=key,
            from_addr=parsed.get("From", ""),
            to=parsed.get("To", ""),
            subject=parsed.get("Subject", "(no subject)"),
            date=parsed.get("Date", ""),
            body=body or "",
            html=html,
            raw=parsed,
            read="S" in msg.get_flags(),
        )


class Mailbox:
    """Manage a local Maildir."""

    def __init__(self, path: str):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)

        # Standard folders
        self.inbox = self._get_folder("inbox")
        self.sent = self._get_folder("sent")
        self.drafts = self._get_folder("drafts")

    def _get_folder(self, name: str) -> mailbox.Maildir:
        folder_path = self.path / name
        md = mailbox.Maildir(str(folder_path), create=True)
        return md

    def store(self, raw_bytes: bytes, folder: str = "inbox", flags: str = "") -> str:
        """Store a raw email message. Returns the Maildir key."""
        md = self._get_folder(folder)
        msg = mailbox.MaildirMessage(raw_bytes)
        if flags:
            msg.set_flags(flags)
        key = md.add(msg)
        md.flush()
        return key

    def store_sent(self, raw_bytes: bytes) -> str:
        """Store a sent message."""
        return self.store(raw_bytes, folder="sent", flags="S")

    def list_messages(self, folder: str = "inbox", limit: int = 50) -> List[Message]:
        """List messages in a folder, newest first."""
        md = self._get_folder(folder)
        messages = []
        for key in md.keys():
            try:
                msg = md[key]
                messages.append(Message.from_maildir_message(key, msg))
            except Exception:
                continue

        # Sort by date, newest first
        messages.sort(key=lambda m: m.date, reverse=True)
        return messages[:limit]

    def get_message(self, key: str, folder: str = "inbox") -> Optional[Message]:
        """Get a single message by key and mark it as read."""
        md = self._get_folder(folder)
        try:
            msg = md[key]
            # Mark as read
            msg.add_flag("S")
            md[key] = msg
            md.flush()
            return Message.from_maildir_message(key, msg)
        except KeyError:
            return None

    def count(self, folder: str = "inbox") -> dict:
        """Count total and unread messages."""
        md = self._get_folder(folder)
        total = 0
        unread = 0
        for key in md.keys():
            total += 1
            msg = md[key]
            if "S" not in msg.get_flags():
                unread += 1
        return {"total": total, "unread": unread}

    def delete(self, key: str, folder: str = "inbox"):
        """Remove a message."""
        md = self._get_folder(folder)
        try:
            md.remove(key)
            md.flush()
        except KeyError:
            pass
