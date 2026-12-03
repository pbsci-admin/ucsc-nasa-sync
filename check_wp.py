"""Verify WordPress credentials and setup. Read-only."""
import os
import sys

import requests

base = os.environ["WP_URL"].rstrip("/")
auth = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
if not base.startswith("https://"):
    sys.exit("WP_URL must start with https://")

# The site drops connections that use the default python-requests User-Agent.
headers = {"User-Agent": "stem-sync/0.1"}

ok = True
for label, path in [("login", "users/me?context=edit"),
                    ("post type", "types/opportunity?context=edit"),
                    ("posts", "opportunity?status=any&per_page=1&context=edit"),
                    ("taxonomy type", "taxonomies/opportunity-type"),
                    ("taxonomy level", "taxonomies/education-level")]:
    r = requests.get(f"{base}/wp-json/wp/v2/{path}", auth=auth, headers=headers, timeout=30)
    print(f"{label}: HTTP {r.status_code}")
    if not r.ok:
        print("  reply:", " ".join(r.text.split())[:200])
    ok = ok and r.ok
sys.exit(0 if ok else 1)
