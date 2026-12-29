"""Generate project-local environment files (.env or .env.prod) with fresh random secrets.

Never overwrites an existing secrets file.
"""

from __future__ import annotations

import argparse
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def generate_env_file(*, mode: str = "dev", output_path: Path | None = None) -> tuple[bool, Path]:
    if mode == "prod":
        template_path = ROOT / ".env.prod.example"
        target_path = output_path or (ROOT / ".env.prod")
        replacements = {
            "change-me-min-24-char-ops-token": secrets.token_urlsafe(24),
            "change-me-strong-admin-password": secrets.token_urlsafe(20),
            "change-me-strong-host-password": secrets.token_urlsafe(20),
            "change-me-strong-server-password": secrets.token_urlsafe(20),
            "change-me-strong-tx-password": secrets.token_urlsafe(20),
            "change-me-strong-budget-password": secrets.token_urlsafe(20),
            "change-me-strong-analytics-password": secrets.token_urlsafe(20),
            "change-me-strong-redis-password": secrets.token_urlsafe(24),
            "change-me-strong-32-plus-char-session-secret": secrets.token_urlsafe(36),
            "change-me-strong-32-plus-char-mcp-identity-secret": secrets.token_urlsafe(36),
            "change-me-strong-32-plus-char-approval-secret": secrets.token_urlsafe(36),
        }
    else:
        template_path = ROOT / ".env.example"
        target_path = output_path or (ROOT / ".env")
        replacements = {
            "change-me-admin-password": secrets.token_urlsafe(18),
            "change-me-host-password": secrets.token_urlsafe(18),
            "change-me-server-password": secrets.token_urlsafe(18),
            "change-me-tx-password": secrets.token_urlsafe(18),
            "change-me-budget-password": secrets.token_urlsafe(18),
            "change-me-analytics-password": secrets.token_urlsafe(18),
            "change-me-session-secret-min-32-chars": secrets.token_urlsafe(36),
            "change-me-mcp-identity-secret-min-32-chars": secrets.token_urlsafe(36),
            "change-me-approval-secret-min-32-chars": secrets.token_urlsafe(36),
        }

    if target_path.exists():
        print(f"{target_path.name} already exists; leaving existing secrets untouched.")
        return False, target_path

    output = template_path.read_text(encoding="utf-8")
    for placeholder, value in replacements.items():
        if placeholder not in output:
            raise RuntimeError(f"Expected placeholder {placeholder!r} missing from {template_path.name}")
        output = output.replace(placeholder, value)

    if "change-me-" in output:
        raise RuntimeError(f"Unreplaced placeholder remains in generated {target_path.name}")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target_path.open("x", encoding="utf-8") as stream:
            stream.write(output)
    except FileExistsError:
        print(f"{target_path.name} already exists; leaving existing secrets untouched.")
        return False, target_path
    print(f"Created {target_path.name} with fresh independent random secrets (ignored by Git).")
    return True, target_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate local .env or .env.prod without overwriting existing files.")
    parser.add_argument("--mode", choices=("dev", "prod"), default="dev")
    parser.add_argument("--output", type=Path, default=None, help="Optional explicit destination file path.")
    args = parser.parse_args()
    generate_env_file(mode=args.mode, output_path=args.output)


if __name__ == "__main__":
    main()
