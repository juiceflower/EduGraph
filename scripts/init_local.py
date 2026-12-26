"""Create local credentials once; never print values or overwrite an existing .env."""

import secrets
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    target = ROOT / ".env"
    if target.exists():
        print("Existing .env preserved.")
    else:
        text = (ROOT / ".env.example").read_text(encoding="utf8")
        text = text.replace("replace-with-another-local-random-password", secrets.token_urlsafe(24))
        # Independent password per service.
        while "replace-with-local-random-password" in text:
            text = text.replace("replace-with-local-random-password", secrets.token_urlsafe(24), 1)
        with target.open("x", encoding="utf8") as f:
            f.write(text)
        print("Created ignored .env with local random database passwords; model keys are empty.")
    occupied = []
    for port in (13306, 17474, 17687, 16379, 8100, 5173):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                occupied.append(port)
    print("Listening project ports:", occupied, "(expected when already started)")
