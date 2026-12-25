"""`agentack-agents "a landing page for a bakery"`: runs the pipeline and prints events and the URL."""

import argparse
import base64
import logging
import sys
from pathlib import Path

from agent.checks import PAID_EXTENSIONS, TEXT_EXTENSIONS, AccountRulesMissing, extension, limits_from, site_room
from agent.config import Settings
from agent.stock import from_settings as stock_from_settings
from agent.pipeline import Event, Models, make_llms, rename_request, run_pipeline
from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import SiteFile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentack-agents", description="Build and publish a website on AgenTack.")
    parser.add_argument("request", help='what to build, e.g. "a website for a bakery in Lisbon"')
    parser.add_argument("--site-id", help="follow-up: change this existing site (requires --from)")
    parser.add_argument("--from", dest="from_dir", type=Path, help="folder holding the site's current files")
    parser.add_argument("--out", type=Path, help="also write the published files to this folder")
    parser.add_argument("-v", "--verbose", action="store_true", help="log stage timings and token counts")
    args = parser.parse_args(argv)
    if args.site_id and not args.from_dir and not rename_request(args.request):
        parser.error("--site-id needs --from with the site's current files (except for a rename)")

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s %(message)s",
    )
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = Settings()
    if missing := settings.missing_cli():
        print(f"error: missing settings: {', '.join(missing)} (see .env.example)", file=sys.stderr)
        return 2

    current = read_site_dir(args.from_dir) if args.from_dir else None
    agentack = AgenTackClient(settings.agentack_api_base_url, settings.agentack_api_key.get_secret_value())
    try:
        account = agentack.verify_key()
    except AgenTackError as exc:
        print(f"error: AgenTack key check failed ({exc.code})", file=sys.stderr)
        return 1

    try:
        limits = limits_from(account)
    except AccountRulesMissing:
        print("error: AgenTack did not say what this account may upload", file=sys.stderr)
        return 1
    if not args.site_id and not site_room(account):
        print("error: site_limit: this account has as many sites as it may have", file=sys.stderr)
        return 1

    models = Models(settings.llm_model_planner, settings.llm_model_builder, settings.llm_model_reviewer)

    exit_code = 1
    for event in run_pipeline(
        args.request,
        llm=make_llms(settings),
        agentack=agentack,
        models=models,
        site_id=args.site_id,
        current_files=current,
        allow_name=account.get("kind") != "trial",  # trial keys can't choose a site name
        limits=limits,
        stock=stock_from_settings(settings),
        changes_only=settings.llm_edit_mode == "patch",
        fix_changes_only=settings.llm_fix_mode == "patch",
    ):
        if line := format_event(event):
            print(line, flush=True)
        if event.type == "published":
            exit_code = 0
            if args.out and event.files:
                write_site_dir(args.out, event.files)
                print(f"  files written to {args.out}")
        elif event.type == "renamed":
            exit_code = 0
        elif event.type == "refused":
            exit_code = 3
    return exit_code


def format_event(event: Event) -> str | None:
    d = event.data
    match event.type:
        case "plan":
            return f"… plan: {d['summary']} ({', '.join(d['pages'])})"
        case "file":
            return f"    {d['path']}"
        case "preview":
            return None  # drafts are a service feature; the CLI writes files with --out
        case "checks" | "review":
            items = d.get("problems", d.get("issues", []))
            return "\n".join(f"    ! {item}" for item in items) or None
        case "summary":
            lines = [f"  {d['text']}"] + [f"  made up: {m['what']}: {m['value']}" for m in d["made_up"]]
            return "\n".join(lines)
        case "fixing":
            return f"… fixing ({d['n_issues']} issue{'s' if d['n_issues'] != 1 else ''}, round {d['round']})"
        case "published":
            return f"✓ published: {d['url']}\n  site_id: {d['site_id']}  version: {d.get('version')}"
        case "renamed":
            return f"✓ renamed: {d['url']}"
        case "refused":
            return f"✗ refused: {d['reason']}"
        case "failed":
            return f"✗ failed: {d['code']}" + (f" ({d['reason']})" if d.get("reason") else "")
        case _:
            return f"… {event.type}"


def read_site_dir(root: Path) -> list[SiteFile]:
    files = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if not path.is_file() or any(part.startswith(".") for part in rel.split("/")):
            continue
        ext = extension(rel)
        if ext not in PAID_EXTENSIONS:
            continue
        if ext in TEXT_EXTENSIONS:
            files.append(SiteFile(path=rel, content=path.read_text(encoding="utf-8")))
        else:
            files.append(SiteFile(path=rel, content=base64.b64encode(path.read_bytes()).decode(), encoding="base64"))
    return files


def write_site_dir(root: Path, files: list[SiteFile]) -> None:
    root = root.resolve()
    for f in files:
        target = (root / f.path).resolve()
        if not target.is_relative_to(root):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if f.encoding == "base64":
            target.write_bytes(base64.b64decode(f.content))
        else:
            target.write_text(f.content, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
