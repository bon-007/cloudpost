# cloudpost

A minimal mail transfer agent for domains using [Cloudflare Email Routing](https://developers.cloudflare.com/email-routing/).

Cloudflare Email Routing handles inbound email beautifully — custom addresses, catch-all rules, forwarding to any destination. But it doesn't send. cloudpost fills that gap.

## How it works

Cloudflare Email Routing accepts inbound mail for your domain and forwards it to configured destinations. cloudpost exploits a useful property of this system: when you send a DKIM-signed email **to your own domain's Cloudflare MX servers**, Cloudflare verifies the signature, accepts the message, and forwards it according to your routing rules.

This means you can send authenticated email as any address on your domain from **any machine, any IP, any network** — as long as you have the DKIM private key. No static IP required. No email provider. No monthly bill.

For external recipients (addresses not on your domain), cloudpost delivers directly to the recipient's MX server. This requires your sending IP to have decent reputation and proper SPF records.

**Two delivery modes:**

- **relay** — Send to your own domain via Cloudflare MX, let routing rules forward to the real destination. Works from any IP because Cloudflare trusts the DKIM signature. Limited to addresses that route through your domain.
- **direct** — Deliver straight to the recipient's MX server. Requires your sending IP to be in SPF and have decent reputation. Works for any recipient on the internet.
- **auto** (default) — Uses relay for same-domain recipients, direct for everyone else.

## Quick start

```bash
pip install cloudpost

# Interactive setup — generates DKIM keys, config, DNS records
cloudpost setup

# Add the DNS records it prints to Cloudflare

# Verify everything is configured
cloudpost verify

# Send a test
cloudpost test you@yourdomain.com

# Send an email
cloudpost send recipient@example.com "Subject" "Message body"
```

## Setup

### 1. Install

```bash
pip install cloudpost
```

Or from source:

```bash
git clone https://github.com/cloudpost/cloudpost
cd cloudpost
pip install .
```

### 2. Run the setup wizard

```bash
cloudpost setup
```

This will:
- Generate a 2048-bit RSA DKIM key pair
- Create a `cloudpost.yaml` config file
- Print the DNS records you need to add

### 3. Add DNS records

Add the records from the setup output to your domain in the Cloudflare dashboard:

- **DKIM TXT record** — Required. Lets receiving servers verify your signatures.
- **SPF TXT record** — Required for direct delivery. Add your server's IP.
- **DMARC TXT record** — Recommended. Tells receivers what to do with unsigned mail.

### 4. Verify

```bash
cloudpost verify
```

This checks that your DNS records are published and your config is valid.

## Usage

### Command line

```bash
# Simple send
cloudpost send user@example.com "Hello" "This is the message body"

# Specify sender
cloudpost send -f press@yourdomain.com user@example.com "Press inquiry" "..."

# Pipe body from stdin
echo "Message body" | cloudpost send user@example.com "Subject"

# Force relay mode (via Cloudflare MX)
cloudpost send -m relay user@yourdomain.com "Internal" "Routed through CF"

# JSON output
cloudpost send --json user@example.com "Test" "Body"
```

### HTTP API

Start the server:

```bash
cloudpost serve
```

Send via HTTP:

```bash
curl -X POST http://localhost:2525/send \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "to": "user@example.com",
    "subject": "Hello from cloudpost",
    "body": "Plain text body",
    "html": "<h1>Optional HTML</h1>"
  }'
```

Health check:

```bash
curl http://localhost:2525/health
```

### Python API

```python
from cloudpost.config import Config
from cloudpost.sender import Sender

config = Config.load()
sender = Sender(config)

result = sender.send(
    to="user@example.com",
    subject="Hello",
    body="Sent from Python",
    from_addr="me@mydomain.com",
)
```

## Configuration

cloudpost looks for config in these paths (first match wins):

1. `./cloudpost.yaml`
2. `~/.config/cloudpost/config.yaml`
3. `/etc/cloudpost/config.yaml`

Or specify a path: `cloudpost -c /path/to/config.yaml`

```yaml
# Required
domain: yourdomain.com
dkim_private_key_path: /path/to/key.pem
dkim_selector: cloudpost

# Optional
default_from: mail@yourdomain.com
api_host: "127.0.0.1"
api_port: 2525
api_token: "your-secret-token"
log_level: INFO
```

## Running as a service

A systemd unit file is included:

```bash
# Create system user
sudo useradd -r -s /usr/sbin/nologin cloudpost

# Install config and keys
sudo mkdir -p /etc/cloudpost
sudo cp cloudpost.yaml /etc/cloudpost/
sudo cp keys/your-key.pem /etc/cloudpost/
sudo chown -R cloudpost:cloudpost /etc/cloudpost
sudo chmod 600 /etc/cloudpost/*.pem

# Install and start service
sudo cp cloudpost.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cloudpost
```

## Requirements

- Python 3.9+
- A domain using Cloudflare Email Routing
- A DKIM key pair (the setup wizard generates one)

## Dependencies

- [dkimpy](https://launchpad.net/dkimpy) — DKIM signing
- [dnspython](https://www.dnspython.org/) — DNS lookups
- [PyYAML](https://pyyaml.org/) — Config parsing
- [cryptography](https://cryptography.io/) — Key generation
- [werkzeug](https://werkzeug.palletsprojects.com/) — HTTP server (optional, falls back to stdlib)

## Philosophy

In the spirit of early internet services: do one thing, do it well, run it on anything. cloudpost is a single-purpose tool. It signs email and hands it to Cloudflare. No user management. No inbox. No web UI. No database. Just a DKIM key, a DNS record, and a Python process.

## License

MIT
