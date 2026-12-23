#!/usr/bin/env python3
"""Provision or rotate authentication secrets for Mitsubishi ILP IR Control.

Creates:
- /etc/mitsubishi-ilp/secrets.env (API_TOKEN, SESSION_SECRET) -> mode 0640 (root:ilp)
- /var/lib/mitsubishi-ilp/ui_auth.json (scrypt UI password hash) -> mode 0600 (ilp:ilp)
"""

import argparse
import getpass
import grp
import hashlib
import json
import os
import pwd
import secrets
import tempfile
from datetime import datetime, timezone

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_SALT_BYTES = 16


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def validate_new_password(password: str):
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters long"
    return None


def parse_env_file(path: str) -> dict:
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def write_atomic(path: str, content: str, mode: int, uid: int = -1, gid: int = -1) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", dir=parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if uid != -1 or gid != -1:
            os.chown(tmp_path, uid, gid)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def prompt_password() -> str:
    while True:
        pw1 = getpass.getpass("Enter UI admin password (min 12 chars): ")
        err = validate_new_password(pw1)
        if err:
            print(f"Error: {err}")
            continue
        pw2 = getpass.getpass("Confirm UI admin password: ")
        if pw1 != pw2:
            print("Error: Passwords do not match. Try again.")
            continue
        return pw1


def resolve_user_group(user_name: str, group_name: str):
    uid = -1
    gid = -1
    try:
        uid = pwd.getpwnam(user_name).pw_uid
    except KeyError:
        pass
    try:
        gid = grp.getgrnam(group_name).gr_gid
    except KeyError:
        pass
    return uid, gid


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Provision or rotate Mitsubishi ILP IR Control auth credentials."
    )
    parser.add_argument(
        "--secrets-env",
        default="/etc/mitsubishi-ilp/secrets.env",
        help="Path to secrets.env (default: /etc/mitsubishi-ilp/secrets.env)",
    )
    parser.add_argument(
        "--ui-auth-file",
        default="/var/lib/mitsubishi-ilp/ui_auth.json",
        help="Path to ui_auth.json (default: /var/lib/mitsubishi-ilp/ui_auth.json)",
    )
    parser.add_argument("--service-user", default="ilp", help="Systemd service user (default: ilp)")
    parser.add_argument("--service-group", default="ilp", help="Systemd service group (default: ilp)")
    parser.add_argument("--rotate-api-token", action="store_true", help="Generate a new API_TOKEN")
    parser.add_argument(
        "--rotate-session-secret", action="store_true", help="Generate a new SESSION_SECRET"
    )
    parser.add_argument("--reset-password", action="store_true", help="Reset UI admin password")
    args = parser.parse_args()

    is_root = os.geteuid() == 0
    svc_uid, svc_gid = resolve_user_group(args.service_user, args.service_group) if is_root else (-1, -1)

    # 1. Provision or update secrets.env
    env_vals = parse_env_file(args.secrets_env)
    api_token_changed = False
    session_secret_changed = False

    if not env_vals.get("API_TOKEN") or args.rotate_api_token:
        env_vals["API_TOKEN"] = secrets.token_urlsafe(32)
        api_token_changed = True

    if not env_vals.get("SESSION_SECRET") or args.rotate_session_secret:
        env_vals["SESSION_SECRET"] = secrets.token_urlsafe(32)
        session_secret_changed = True

    if api_token_changed or session_secret_changed or not os.path.exists(args.secrets_env):
        secrets_dir = os.path.dirname(os.path.abspath(args.secrets_env))
        os.makedirs(secrets_dir, exist_ok=True)
        if is_root and svc_gid != -1:
            os.chmod(secrets_dir, 0o750)
            os.chown(secrets_dir, 0, svc_gid)

        env_content = (
            "# Generated by scripts/setup_auth.py - DO NOT COMMIT\n"
            f"API_TOKEN={env_vals['API_TOKEN']}\n"
            f"SESSION_SECRET={env_vals['SESSION_SECRET']}\n"
        )
        write_atomic(
            args.secrets_env,
            env_content,
            mode=0o640 if (is_root and svc_gid != -1) else 0o600,
            uid=0 if is_root else -1,
            gid=svc_gid if is_root else -1,
        )
        print(f"Updated {args.secrets_env}")
    else:
        print(f"Keeping existing API_TOKEN and SESSION_SECRET in {args.secrets_env}")

    # 2. Provision or reset ui_auth.json
    need_password = args.reset_password or not os.path.exists(args.ui_auth_file)
    if need_password:
        current_version = 0
        if os.path.exists(args.ui_auth_file):
            try:
                with open(args.ui_auth_file, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                    current_version = int(existing.get("password_version", 0))
            except Exception:
                current_version = 0

        password = prompt_password()
        pw_hash = hash_password(password)
        payload = {
            "password_hash": pw_hash,
            "password_version": current_version + 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        auth_dir = os.path.dirname(os.path.abspath(args.ui_auth_file))
        os.makedirs(auth_dir, exist_ok=True)
        if is_root and svc_uid != -1 and svc_gid != -1:
            os.chmod(auth_dir, 0o750)
            os.chown(auth_dir, svc_uid, svc_gid)

        write_atomic(
            args.ui_auth_file,
            json.dumps(payload, indent=2) + "\n",
            mode=0o600,
            uid=svc_uid if is_root else -1,
            gid=svc_gid if is_root else -1,
        )
        print(f"Updated UI password hash in {args.ui_auth_file} (version {payload['password_version']})")
    else:
        print(f"Keeping existing UI password hash in {args.ui_auth_file} (use --reset-password to change)")

    if api_token_changed:
        print("\n=== Home Assistant API Token (copy into HA integration config) ===")
        print(env_vals["API_TOKEN"])
        print("==================================================================")

    if api_token_changed or session_secret_changed:
        print("\nRestart the service to apply updated environment secrets:")
        print("  sudo systemctl restart mitsubishi-ilp.service")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
