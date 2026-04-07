#!/bin/bash
# Example: Send email via the cloudpost HTTP API using curl.
#
# Start the server first:  cloudpost serve
#
# The API listens on localhost:2525 by default.

TOKEN="your-api-token-here"

# Simple text email
curl -s -X POST http://localhost:2525/send \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "to": "recipient@example.com",
    "subject": "Hello from cloudpost",
    "body": "This was sent via the cloudpost HTTP API."
  }' | python3 -m json.tool

echo

# HTML email with custom sender
curl -s -X POST http://localhost:2525/send \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "to": "recipient@example.com",
    "from": "press@example.com",
    "subject": "Press release",
    "body": "Plain text version of the press release.",
    "html": "<h1>Press Release</h1><p>HTML version.</p>",
    "reply_to": "media@example.com"
  }' | python3 -m json.tool

echo

# Health check
curl -s http://localhost:2525/health | python3 -m json.tool
