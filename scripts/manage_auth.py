"""Local operator tools. Never provision from a username found in historical metadata."""

import argparse
import getpass
import sqlite3
import warnings
from typing import Any

from app.config.settings import get_settings
from app.repositories.auth_repository import AuthRepository
from app.services.auth_service import AuthError, AuthService


def inventory(collection: Any) -> dict[str, int]:
    """Read metadata only and emit counts, never historical tenant identifiers."""
    owners = set()
    missing = 0
    offset = 0
    while True:
        page = collection.get(limit=500, offset=offset, include=["metadatas"])
        if not page["ids"]:
            break
        for item in page["metadatas"]:
            value = (item or {}).get("user_id")
            if isinstance(value, str) and value:
                owners.add(value)
            else:
                missing += 1
        offset += len(page["ids"])
    return {
        "quarantined_chunks": offset,
        "legacy_identifiers": len(owners),
        "missing_owner": missing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("provision").add_argument("username")
    commands.add_parser("dry-run")
    args = parser.parse_args()
    settings = get_settings()
    if args.command == "dry-run":
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        client = chromadb.HttpClient(
            host=settings.CHROMA_HOST,
            port=settings.CHROMA_PORT,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        print(inventory(client.get_collection(settings.CHROMA_COLLECTION_NAME)))
        return
    repo = AuthRepository(settings.AUTH_DATABASE_PATH)
    repo.initialize(create=args.command == "init")
    if args.command == "provision":
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("Password (15-128 characters): ")
            if password != getpass.getpass("Confirm: "):
                raise SystemExit("Passwords differ")
        AuthService(settings).provision(args.username, password)
        print("Provisioned a new account with an empty personal tenant.")


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, AuthError, getpass.GetPassWarning) as exc:
        raise SystemExit(
            "Unable to complete identity operation. Check database, input and terminal."
        ) from exc
