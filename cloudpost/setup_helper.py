"""
Interactive setup helper for cloudpost.

Generates DKIM keys, produces DNS records to add, creates the config file,
and verifies everything works. Designed to be run once when you first set
up cloudpost for a domain.
"""

import os
import sys
import base64
import secrets
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization


def generate_dkim_keypair(
    domain: str,
    selector: str = "cloudpost",
    key_dir: str = ".",
) -> dict:
    """
    Generate a DKIM RSA key pair and return the DNS record details.

    Returns:
        dict with private_key_path, dns_name, dns_value
    """
    key_dir = Path(key_dir)
    key_dir.mkdir(parents=True, exist_ok=True)

    # Generate 2048-bit RSA key
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    # Save private key
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )

    key_path = key_dir / f"{selector}.{domain}.pem"
    with open(key_path, "wb") as f:
        f.write(private_pem)
    os.chmod(key_path, 0o600)

    # Extract public key for DNS
    public_der = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    public_b64 = base64.b64encode(public_der).decode()

    return {
        "private_key_path": str(key_path),
        "dns_name": f"{selector}._domainkey.{domain}",
        "dns_type": "TXT",
        "dns_value": f"v=DKIM1; k=rsa; p={public_b64}",
    }


def generate_config(
    domain: str,
    dkim_key_path: str,
    selector: str = "cloudpost",
    default_from: str = "",
    api_port: int = 2525,
) -> str:
    """Generate a cloudpost.yaml config file."""
    api_token = secrets.token_urlsafe(32)
    if not default_from:
        default_from = f"mail@{domain}"

    return f"""# cloudpost configuration
# https://github.com/cloudpost/cloudpost

domain: {domain}
dkim_private_key_path: {dkim_key_path}
dkim_selector: {selector}

# Default sender address when none is specified
default_from: {default_from}

# Cloudflare MX servers (you shouldn't need to change these)
mx_servers:
  - route1.mx.cloudflare.net
  - route2.mx.cloudflare.net
  - route3.mx.cloudflare.net

# API server (listens on localhost only by default)
api_host: "127.0.0.1"
api_port: {api_port}
api_token: "{api_token}"

# Logging
log_level: INFO
# log_file: /var/log/cloudpost.log

# Archive sent messages (optional)
# sent_dir: /var/lib/cloudpost/sent
"""


def dns_records_needed(domain: str, dkim_dns: dict, server_ip: str = None) -> str:
    """
    Return a human-readable summary of DNS records to add.
    """
    lines = [
        f"DNS records to add for {domain}:",
        f"{'='*60}",
        "",
        "1. DKIM Record (required)",
        f"   Type:  TXT",
        f"   Name:  {dkim_dns['dns_name']}",
        f"   Value: {dkim_dns['dns_value'][:60]}...",
        f"   (Full value is {len(dkim_dns['dns_value'])} characters)",
        "",
    ]

    if server_ip:
        lines.extend([
            "2. SPF Record (update existing or create new)",
            f"   Type:  TXT",
            f"   Name:  {domain}",
            f"   Value: v=spf1 ip4:{server_ip} include:_spf.mx.cloudflare.net ~all",
            "",
        ])

    lines.extend([
        "3. DMARC Record (recommended)",
        f"   Type:  TXT",
        f"   Name:  _dmarc.{domain}",
        f"   Value: v=DMARC1; p=none; rua=mailto:dmarc@{domain}",
        "",
        "Add these records in your Cloudflare DNS dashboard.",
        "Changes propagate within minutes on Cloudflare.",
    ])

    return "\n".join(lines)


def run_setup():
    """Interactive setup wizard."""
    print("cloudpost setup")
    print("=" * 40)
    print()

    domain = input("Domain (e.g., example.com): ").strip()
    if not domain:
        print("Domain is required.")
        sys.exit(1)

    selector = input(f"DKIM selector [cloudpost]: ").strip() or "cloudpost"
    default_from = input(f"Default from address [mail@{domain}]: ").strip()
    if not default_from:
        default_from = f"mail@{domain}"

    key_dir = input("Key directory [./keys]: ").strip() or "./keys"

    print()
    print("Generating DKIM key pair...")
    dkim_info = generate_dkim_keypair(domain, selector, key_dir)
    print(f"  Private key: {dkim_info['private_key_path']}")
    print()

    # Generate config
    config_text = generate_config(
        domain=domain,
        dkim_key_path=dkim_info["private_key_path"],
        selector=selector,
        default_from=default_from,
    )

    config_path = Path("cloudpost.yaml")
    with open(config_path, "w") as f:
        f.write(config_text)
    print(f"Config written to: {config_path}")
    print()

    # Show DNS records
    print(dns_records_needed(domain, dkim_info))
    print()

    # Save the full DKIM DNS value to a file for easy copy-paste
    dns_file = Path(key_dir) / f"{selector}._domainkey.{domain}.txt"
    with open(dns_file, "w") as f:
        f.write(dkim_info["dns_value"])
    print(f"Full DKIM DNS value saved to: {dns_file}")
    print()
    print("Next steps:")
    print("  1. Add the DNS records above in Cloudflare")
    print("  2. Start the server:  cloudpost serve")
    print("  3. Send a test:       cloudpost send test@example.com 'Hello'")
