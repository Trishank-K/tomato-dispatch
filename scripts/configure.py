"""Create a local evaluation configuration once, preserving any existing secrets."""

import secrets
from pathlib import Path

if __name__ == "__main__":
    template = Path(".env.example").read_text()
    try:
        with Path(".env").open("x") as output:
            output.write(
                template.replace(
                    "JWT_SECRET=", "JWT_SECRET=" + secrets.token_urlsafe(48)
                )
            )
    except FileExistsError:
        print("Keeping existing .env")
    else:
        print("Created .env for local evaluation")
