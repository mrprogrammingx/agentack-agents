"""Deleting the chats of deleted sites and accounts, safe against a wrong answer from AgenTack (docs/API.md, "How long
chats are kept"). A chat goes only when:

- AgenTack says "deleted" of that exact site. "live", "unknown" or a missing id is no reason, and takes back an earlier one.
- It said so in two checks at least 12 hours apart. The first one is kept in the database, so a restart changes nothing.
- The check stays under the brake: more than 10 chats, or more than 20% of the chats with a site, and none is deleted.

One deleted account may go over the brake: AgenTack must have named the account itself as deleted as well as each of its
sites, twice, and everything else in that check must stay under it. What the brake holds back waits for the operator:

    python -m agent.deletions             what is waiting
    python -m agent.deletions --approve   let what has waited its 12 hours go with the next hourly check
"""

import argparse
import logging
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from agent import credits
from agent.store import Store

log = logging.getLogger(__name__)

WAIT_SECONDS = 12 * 3600
MAX_CHATS = 10
MAX_SHARE = 0.2


def check(store: Store, client: credits.Credits, account_hash: Callable[[str], str], now: float) -> int:
    """One check: how many chats were deleted. Raises credits.SitesUnknown, with nothing changed, without a clear answer."""
    chats = store.chat_keys()
    states, accounts = credits.sites_status(client, sorted({c["site_id"] for c in chats if c["site_id"]}))
    owners = {account_hash(a) for a in accounts} & {c["owner_hash"] for c in chats}
    alive = {c["owner_hash"] for c in chats if states.get(c["site_id"]) == "live"}
    if owners & alive:
        log.error("retention.contradiction accounts=%d: AgenTack calls them deleted, but they have live sites; ignored", len(owners & alive))
        owners -= alive
    marks = store.mark_deleted([s for s, state in states.items() if state == "deleted"], owners, now)
    due = {key for key, mark in marks.items() if now - mark["first_at"] >= WAIT_SECONDS}

    def goes(chat: dict) -> bool:
        account = ("account", chat["owner_hash"])
        if account in marks and account not in due:
            return False  # its sites were seen gone a check earlier: they go together
        return ("site", chat["site_id"]) in due if chat["site_id"] else account in due

    def approved(chat: dict) -> bool:
        return any(marks[k]["approved"] for k in (("site", chat["site_id"]), ("account", chat["owner_hash"])) if k in due)

    doomed = [c for c in chats if goes(c)]
    with_site = sum(1 for c in chats if c["site_id"])
    counted = [c for c in doomed if not approved(c)]
    if _too_many(counted, with_site):
        one = Counter(c["owner_hash"] for c in counted if ("account", c["owner_hash"]) in due).most_common(1)
        if not one or _too_many([c for c in counted if c["owner_hash"] != one[0][0]], with_site):
            log.error("retention.blocked chats=%d with_site=%d of=%d: too many at once, NOTHING was deleted. If AgenTack is right, "
                      "run: python -m agent.deletions --approve", len(counted), sum(1 for c in counted if c["site_id"]), with_site)
            return 0
    log.info("retention.sites %s waiting=%d", " ".join(f"{s}={n}" for s, n in sorted(Counter(states.values()).items())), len(marks) - len(due))
    return store.delete_chats([c["chat_id"] for c in doomed])


def _too_many(chats: list[dict], with_site: int) -> bool:
    return len(chats) > MAX_CHATS or sum(1 for c in chats if c["site_id"]) > MAX_SHARE * with_site


def main(argv: list[str] | None = None) -> int:
    from agent.config import Settings
    from agent.service import DB_FILE

    parser = argparse.ArgumentParser(prog="python -m agent.deletions", description="Chats waiting to be deleted with their site or account.")
    parser.add_argument("--approve", action="store_true", help="let those that waited 12 hours go with the next hourly check, however many")
    args = parser.parse_args(argv)
    store, now = Store(Path(Settings().agent_data_dir) / DB_FILE), time.time()
    marks = store.deletion_marks()
    for (kind, subject), mark in marks.items():
        hours = (now - mark["first_at"]) / 3600
        print(f"{kind} {subject[:36]}  reported deleted {hours:.1f} h ago{'  approved' if mark['approved'] else ''}")
    print(f"{len(marks)} waiting")
    if args.approve:
        print(f"{store.approve_deletions(now - WAIT_SECONDS)} approved; they go with the next hourly check if AgenTack still calls them deleted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
