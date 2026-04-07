"""
cloudpost — A minimal mail transfer agent for Cloudflare Email Routing domains.

Cloudflare Email Routing handles inbound email beautifully: custom addresses,
catch-all rules, forwarding to any destination. But it doesn't send.

cloudpost fills that gap. It's a small, self-contained service that sends
DKIM-signed email through Cloudflare's MX infrastructure. No external email
provider. No API keys to rotate. No monthly bill. Just a DKIM key, a DNS
record, and a Python process.

In the spirit of early internet services: do one thing, do it well,
run it on anything.
"""

__version__ = "0.1.0"
__author__ = "Steve Russell"
