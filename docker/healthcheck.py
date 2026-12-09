"""Docker healthcheck for the web container: GET /healthz/live, exit 0 only on HTTP 200.

Sends the first ALLOWED_HOSTS entry as Host so Django's host check passes.
/healthz/live is exempt from the HTTPS redirect (config.settings.prod).
"""

import os
import sys
import urllib.error
import urllib.request

host = os.environ.get("ALLOWED_HOSTS", "localhost").split(",")[0].strip() or "localhost"
request = urllib.request.Request("http://127.0.0.1:8000/healthz/live", headers={"Host": host})
try:
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
        sys.exit(0 if response.status == 200 else 1)
except (urllib.error.URLError, OSError):
    sys.exit(1)
