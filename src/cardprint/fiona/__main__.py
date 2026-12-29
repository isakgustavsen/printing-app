"""Try the Fiona connection from a terminal.

    uv run python -m cardprint.fiona sources
    uv run python -m cardprint.fiona search "joe cole"
    uv run python -m cardprint.fiona show volunteer <id> [--photo out.png]
    uv run python -m cardprint.fiona show accreditation <id>

FIONA_XAPI_URL and FIONA_XAPI_KEY come from env vars or Infisical (see
cardprint.secrets), e.g. ``infisical run -- uv run python -m cardprint.fiona sources``.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from ..secrets import SecretsError, load_secrets
from . import FionaClient, FionaError, PeopleIndex, PersonKind


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m cardprint.fiona")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sources", help="list guestbooks and volunteer editions")
    s.add_argument("--all", action="store_true", help="include inactive ones")
    q = sub.add_parser("search", help="search people by name in active sources")
    q.add_argument("query")
    q.add_argument("--all", action="store_true", help="include inactive sources")
    d = sub.add_parser("show", help="fetch details on id")
    d.add_argument("kind", choices=[k.value for k in PersonKind])
    d.add_argument("id")
    d.add_argument("--photo", metavar="FILE", help="save the photo here")
    d.add_argument("--raw", action="store_true", help="print the full Fiona response")
    args = p.parse_args(argv)

    secrets = None
    try:
        secrets = load_secrets()
        base, key = secrets.require("FIONA_XAPI_URL"), secrets.require("FIONA_XAPI_KEY")
    except SecretsError as e:
        print(f"error: {e}", file=sys.stderr)
        print("Set them as env vars or in Infisical, paste a setup code in the app, or run via `infisical run -- ...`", file=sys.stderr)
        return 2
    finally:
        if secrets is not None:
            secrets.close()

    try:
        with FionaClient(base, key) as client:
            if args.cmd == "sources":
                for src in client.list_sources(active_only=not args.all):
                    print(f"{src.kind.value:14} {src.id}  {src.name}")
            elif args.cmd == "search":
                idx = PeopleIndex()
                idx.refresh(client, client.list_sources(active_only=not args.all))
                for src, err in idx.errors.items():
                    print(f"! could not load {src.name}: {err}", file=sys.stderr)
                print(f"({len(idx)} people indexed)", file=sys.stderr)
                for hit in idx.search(args.query):
                    src = hit.ref.source.name if hit.ref.source else ""
                    print(f"{hit.score:5.1f}  {hit.ref.kind.value:14} {hit.ref.id}  {hit.ref.name}  [{src}]")
            elif args.cmd == "show":
                holder = client.get_card_holder((PersonKind(args.kind), args.id))
                out = {k: v for k, v in asdict(holder).items() if k != "raw"}
                if args.raw:
                    out["raw"] = holder.raw
                print(json.dumps(out, indent=2, default=str, ensure_ascii=False))
                if args.photo:
                    data = client.get_photo(holder)
                    if data is None:
                        print("no photo on record", file=sys.stderr)
                    else:
                        with open(args.photo, "wb") as f:
                            f.write(data)
                        print(f"photo saved to {args.photo} ({len(data)} bytes)", file=sys.stderr)
    except FionaError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
