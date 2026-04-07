"""
Configuration management for cloudpost.

Configuration lives in a YAML file. The defaults are sane for Cloudflare
Email Routing. Most users only need to set their domain and point to
their DKIM private key.
"""

import os
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

DEFAULT_CONFIG_PATHS = [
    Path("./cloudpost.yaml"),
    Path("~/.config/cloudpost/config.yaml").expanduser(),
    Path("/etc/cloudpost/config.yaml"),
]


@dataclass
class Config:
    # Required
    domain: str = ""
    dkim_private_key_path: str = ""
    dkim_selector: str = "cloudpost"

    # Cloudflare MX servers (these rarely change)
    mx_servers: list = field(default_factory=lambda: [
        "route1.mx.cloudflare.net",
        "route2.mx.cloudflare.net",
        "route3.mx.cloudflare.net",
    ])
    mx_port: int = 25

    # Sending defaults
    default_from: str = ""
    ehlo_domain: str = ""

    # HTTP API server
    api_host: str = "127.0.0.1"
    api_port: int = 8025

    api_token: str = ""

    # Smarthost relay (authenticated SMTP through an external server)
    # Use this when your sending IP is blocklisted (e.g., datacenter/cloud IPs
    # on Spamhaus PBL). The smarthost accepts authenticated SMTP and delivers
    # with its own clean reputation. Works with any SMTP relay: your own VPS
    # running Postfix, Google Workspace smtp-relay, SendGrid, Mailgun, etc.
    smarthost_host: str = ""
    smarthost_port: int = 587
    smarthost_username: str = ""
    smarthost_password: str = ""
    smarthost_tls: str = "starttls"  # "starttls", "ssl", or "none"

    # Local SMTP gateway
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 2525

    # IMAP fetch (inbound mail)
    imap_host: str = ""
    imap_port: int = 993
    imap_ssl: bool = True
    imap_username: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    imap_poll_interval: int = 60  # seconds
    imap_delete_after_fetch: bool = False
    imap_mark_read: bool = True

    # Local Maildir path
    maildir: str = ""

    # Logging
    log_level: str = "INFO"
    log_file: Optional[str] = None

    # Maildir for sent messages (legacy, use maildir instead)
    sent_dir: Optional[str] = None

    def __post_init__(self):
        if not self.ehlo_domain and self.domain:
            self.ehlo_domain = self.domain
        if not self.default_from and self.domain:
            self.default_from = f"mail@{self.domain}"
        if not self.maildir and self.domain:
            self.maildir = str(
                Path("~/.local/share/cloudpost").expanduser() / self.domain
            )

    @classmethod
    def load(cls, path: Optional[str] = None) -> "Config":
        """Load config from file. Tries default paths if none specified."""
        if path:
            config_path = Path(path)
        else:
            config_path = None
            for p in DEFAULT_CONFIG_PATHS:
                if p.exists():
                    config_path = p
                    break

        if config_path is None or not config_path.exists():
            return cls()

        with open(config_path) as f:
            data = yaml.safe_load(f) or {}

        return cls(**{k: v for k, v in data.items() if hasattr(cls, k)})

    def validate(self) -> list:
        """Return a list of validation errors, or empty list if valid."""
        errors = []
        if not self.domain:
            errors.append("domain is required")
        if not self.dkim_private_key_path:
            errors.append("dkim_private_key_path is required")
        elif not Path(self.dkim_private_key_path).exists():
            errors.append(f"DKIM key not found: {self.dkim_private_key_path}")
        if self.api_token and len(self.api_token) < 16:
            errors.append("api_token should be at least 16 characters")
        return errors

    def validate_smarthost(self) -> list:
        """Return validation errors for smarthost configuration."""
        errors = []
        if not self.smarthost_host:
            errors.append("smarthost_host is required for smarthost delivery")
        if not self.smarthost_username:
            errors.append("smarthost_username is required for smarthost delivery")
        if not self.smarthost_password:
            errors.append("smarthost_password is required for smarthost delivery")
        if self.smarthost_tls not in ("starttls", "ssl", "none"):
            errors.append("smarthost_tls must be 'starttls', 'ssl', or 'none'")
        return errors

    def validate_imap(self) -> list:
        """Return validation errors for IMAP configuration."""
        errors = []
        if not self.imap_host:
            errors.append("imap_host is required for fetching mail")
        if not self.imap_username:
            errors.append("imap_username is required for fetching mail")
        if not self.imap_password:
            errors.append("imap_password is required for fetching mail")
        return errors

    def dkim_private_key(self) -> bytes:
        """Read and return the DKIM private key."""
        with open(self.dkim_private_key_path, "rb") as f:
            return f.read()
