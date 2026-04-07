#!/usr/bin/env python3
"""
Example: Send email programmatically using cloudpost.

This is how you'd use cloudpost from another Python script,
a web application, or a cron job.
"""

from cloudpost.config import Config
from cloudpost.sender import Sender, SendError

# Load config from the default search path
config = Config.load()
sender = Sender(config)

# Simple text email
try:
    result = sender.send(
        to="recipient@example.com",
        subject="Weekly report",
        body="Here's what happened this week...",
    )
    print(f"Sent: {result}")
except SendError as e:
    print(f"Failed: {e}")

# HTML email with custom sender
try:
    result = sender.send(
        to="reader@example.com",
        subject="New post on the blog",
        body="A new post has been published. Read it at https://example.com/post",
        html="<h1>New Post</h1><p>Read it <a href='https://example.com/post'>here</a>.</p>",
        from_addr="blog@example.com",
        reply_to="hello@example.com",
    )
    print(f"Sent: {result}")
except SendError as e:
    print(f"Failed: {e}")
