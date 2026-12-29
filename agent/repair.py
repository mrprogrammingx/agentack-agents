"""Repair a live site whose words vanish under the pointer, changing nothing else: the hover rules in its base.css and
a --tint its text can't be read on. Uses the site owner's own API key (AGENTACK_API_KEY). No model, no cost.

    python -m agent.repair SITE_ID            shows what would change; publishes nothing
    python -m agent.repair SITE_ID --apply    publishes it, unless the site changed in between
"""

import argparse
import difflib

from agent import finish
from agent.config import Settings
from agent.publisher import AgenTackClient
from agent.schemas import SiteFile

_MIX = "color-mix(in srgb, currentColor 10%, transparent)"
RULES = ((".site-nav a:hover { background: var(--tint); }", f".site-nav a:hover {{ background: {_MIX}; }}"),
         (".site-header .nav-toggle__button:hover { background: var(--tint); }", f".site-header .nav-toggle__button:hover {{ background: {_MIX}; }}"),
         ('.site-header .site-nav a[aria-current="page"] { color: var(--accent); background: var(--tint); box-shadow: none;',
          '.site-header .site-nav a[aria-current="page"] { color: var(--ink); background: color-mix(in srgb, var(--ink) 8%, transparent); box-shadow: none;'))


def repaired(files: list[SiteFile]) -> list[SiteFile]:
    """`files` with the repair; a site without our base.css is its owner's own and stays as it is."""
    if not any(f.path == "base.css" for f in files):
        return files
    out = []
    for f in files:
        if f.path == "base.css" and f.encoding == "utf8":
            content = f.content
            for old, new in RULES:
                content = content.replace(old, new)
            f = f.model_copy(update={"content": content})
        out.append(f)
    return finish.sure_tint(out)


def main(argv: list[str] | None = None, client: AgenTackClient | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.repair")
    parser.add_argument("site_id")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if client is None:
        settings = Settings()
        client = AgenTackClient(settings.agentack_api_base_url, settings.agentack_api_key.get_secret_value())
    version, files = client.read_site(args.site_id)
    new = repaired(files)
    was = {f.path: f.content for f in files}
    changed = [f for f in new if f.content != was[f.path]]
    for f in changed:
        print("\n".join(line for line in difflib.unified_diff(was[f.path].splitlines(), f.content.splitlines(), f.path, f.path, lineterm="", n=0)))
    if not changed:
        print("nothing to repair")
    elif args.apply:
        print("published", client.replace_site(args.site_id, new, base_version=version).url)
    else:
        print(f"{len(changed)} file(s) would change; add --apply to publish")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
