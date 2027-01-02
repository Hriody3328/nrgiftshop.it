"""Copy the Google and mail settings from this PC's `.env` to the server and restart the app.

Run it yourself from the project folder (it prints names, never values):

    .venv/Scripts/python deploy/push_env.py           # the real shop
    .venv/Scripts/python deploy/push_env.py --demo    # the test site, with the PayPal sandbox keys

Only the keys below are sent. Addresses, database and SECRET_KEY are never touched, and the PayPal
keys of a PC go to the test site only, never to the real shop. The old server file is kept as
`.env.before-push`, and it is put back when the app does not start with the new one."""

import base64
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = "deploy@173.249.14.4"
SSH_KEY = Path.home() / ".ssh" / "nrgiftshop_vps"
GOOGLE = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET")
MAIL = (
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_USE_TLS",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
    "DEFAULT_FROM_EMAIL",
)
PAYPAL = (
    "PAYPAL_MODE",
    "PAYPAL_CLIENT_ID",
    "PAYPAL_CLIENT_SECRET",
    "PAYPAL_MERCHANT_ID",
    "PAYPAL_WEBHOOK_ID",
)
LIVE_SITE = {
    "dir": "/srv/apps/nrgift",
    "file": "docker/compose.edge.yml",
    "project": "nr-gift-shop",
    "check": False,
}
DEMO_SITE = {
    "dir": "/srv/apps/nrgift-demo",
    "file": "docker/compose.demo.yml",
    "project": "nr-gift-shop-demo",
    "check": True,
}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "mailpit", "mailhog")

# Runs on the server through `python3 -`; `PAYLOAD` and `SITE` are put in front.
REMOTE = r"""
import base64, json, os, shutil, subprocess, sys
new = json.loads(base64.b64decode(PAYLOAD))
os.chdir(SITE["dir"])
compose = ["docker", "compose", "-p", SITE["project"],
           "-f", "docker/compose.prod.yml", "-f", SITE["file"]]
def up():
    cmd = [*compose, "up", "-d", "--wait", "--wait-timeout", "180",
           "web", "tick", "watchdog", "caddy"]
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0
def write(lines):
    fd = os.open(".env.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(".env.tmp", ".env")
shutil.copy2(".env", ".env.before-push")
os.chmod(".env.before-push", 0o600)
kept = [l for l in open(".env").read().splitlines() if l.split("=", 1)[0].strip() not in new]
write(kept + [f"{k}={v}" for k, v in new.items()])
print("Written on the server:", ", ".join(new))
if up():
    print("The app is running with the new settings.")
    if SITE["check"]:
        sys.stdout.flush()
        done = subprocess.run([*compose, "exec", "-T", "web", "python", "manage.py",
                               "paypal_check"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)
        said = (done.stdout + done.stderr).splitlines()
        print("\n".join(l for l in said if "paypal_check" in l))
        sys.exit(done.returncode)
else:
    shutil.copy2(".env.before-push", ".env")
    print("The app did not start: the old settings are back.", "It runs." if up() else "CHECK IT!")
    sys.exit(1)
"""


def read_env(text: str) -> dict[str, str]:
    found = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*", line)
        if match:
            value = match[2]
            if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            found[match[1]] = value
    return found


def quoted(name: str, value: str) -> str:
    """Single quotes keep spaces, `<>` and `$` as they are in a compose env file."""
    if re.fullmatch(r"[A-Za-z0-9@._:/+-]+", value):
        return value
    if "'" in value:
        sys.exit(f"{name} holds a single quote ('): change it or set it on the server by hand.")
    return f"'{value}'"


def paypal_sandbox(env: dict[str, str]) -> dict[str, str]:
    if env.get("PAYPAL_MODE") != "sandbox":
        sys.exit("PAYPAL_MODE in this PC's .env is not sandbox. Nothing was sent.")
    missing = [k for k in PAYPAL if not env.get(k)]
    if missing:
        sys.exit(f"Empty in this PC's .env: {', '.join(missing)}. Nothing was sent.")
    return {k: env[k] for k in PAYPAL}


def choose(env: dict[str, str], demo: bool = False) -> dict[str, str]:
    if not all(env.get(k) for k in GOOGLE):
        sys.exit("The two GOOGLE_OAUTH_ keys are not both set in this PC's .env. Nothing was sent.")
    chosen = {k: env[k] for k in GOOGLE}
    host = env.get("EMAIL_HOST", "")
    if demo:
        print("The test site never sends mail, so no mail settings are sent.")
    elif host and host not in LOCAL_HOSTS and env.get("EMAIL_HOST_USER"):
        if not env.get("EMAIL_HOST_PASSWORD"):
            sys.exit("EMAIL_HOST_PASSWORD is empty in this PC's .env. Nothing was sent.")
        chosen |= {k: env[k] for k in MAIL if env.get(k)}
    else:
        print("Mail settings: none for a real mail server on this PC, so they are not sent.")
    chosen["CUSTOMER_ACCOUNTS_ENABLED"] = "True"
    if demo:
        chosen |= paypal_sandbox(env)
    return {k: quoted(k, v) for k, v in chosen.items()}


def main() -> int:
    if sys.argv[1:] not in ([], ["--demo"]):
        sys.exit("Usage: push_env.py [--demo]")
    demo = sys.argv[1:] == ["--demo"]
    chosen = choose(read_env((ROOT / ".env").read_text(encoding="utf-8-sig")), demo)
    print("Test site." if demo else "The real shop.", "Sending:", ", ".join(chosen))
    payload = base64.b64encode(json.dumps(chosen).encode()).decode()
    command = ["ssh", "-i", str(SSH_KEY), "-o", "IdentitiesOnly=yes", SERVER, "python3 -"]
    program = f'PAYLOAD = "{payload}"\nSITE = {DEMO_SITE if demo else LIVE_SITE!r}\n{REMOTE}'
    return subprocess.run(command, input=program.encode(), check=False).returncode  # noqa: S603


if __name__ == "__main__":
    sys.exit(main())
