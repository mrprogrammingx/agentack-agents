"""Orchestrator: Planner -> Builder -> checks -> Reviewer -> (fix rounds) -> publish.

Yields the public events of docs/API.md (questions, planning, plan, building, file, preview,
checking, checks, reviewing, review, fixing, summary, published, renamed, refused, failed).
A `preview` without "url" carries the round's files: the service stores them as the chat's draft
and fills in the URL. Agents never publish; the URL comes only from AgenTack's response.
"""

import base64
import contextvars
import html as html_lib
import logging
import queue
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace

from agent import autofix, bare, beside, checks, cutoff, claims_fix, dead_ends, details, examples, facts, goods, hours, i18n, invented, keep, look, mend, mood, orders, owner_edits, pages, quality, render, repeats, reword, section_styles, share, structure, unnamed, usage, wording
from agent import stock as stock_photos
from agent.questions import about_the_questions, kinds_skipped, needed, with_contact_question, with_kinds_question
from agent.agents import builder, planner, reviewer
from agent.design import styles
from agent.food import build as food_build
from agent.food.pictures import dish_checker, scene_checker
from agent.events import clip, clip_list
from agent.llm import FallbackLLM, LLMClient, LLMError
from agent.screenshots import Screened
from agent.stock import photo_checker, picture_checker, product_checker
from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import Issue, MadeUp, MasterPlan, Review, SiteFile, SiteFiles

log = logging.getLogger(__name__)

MAX_FIX_ROUNDS = 1  # one paid repair at most, and only for a real fault (worth_a_round)
REPAIR_SECONDS = 240  # no repair starts later than this into a build: the person has waited enough
_EMPTY_PART = re.compile(r"\bempty (?:[\w.<>=\"-]+ )?(?:element|section|container|column|row|list|div|label|dl|ul|heading)\b", re.I)
# AgenTack's site-name rule: 3-30 chars, lowercase letters, digits and hyphens, starts with a letter.
NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")
# Refusals of the *name* (taken, reserved, blocked, not allowed for this key): publish again without it.
_NAME_REFUSED_STATUSES = (403, 409, 422)
# 422s the Builder cannot fix by changing files.
_UNFIXABLE_422 = {"name_unavailable", "name_not_allowed"}  # and a full account (AgenTackError.about_the_account)
_MAX_EVENT_PATH = 200
# The live site was changed while the change was made (409 site_changed): nothing is published, charged or tried again.
SITE_CHANGED = "Your site changed while I was working, so I didn't publish. Send your message again."
# What the person sees when a site is refused as unsafe: fixed words in their language, never the
# model's own text (agent/i18n.py). This is the English one.
SAFETY_REFUSAL = i18n.text("refused", "en")


@dataclass
class Event:
    type: str
    data: dict = field(default_factory=dict)
    # Files on `published` (for saving) and on a draft `preview`. Never part of the public payload.
    files: list[SiteFile] | None = field(default=None, repr=False)
    # Other data for the service only (the draft plan on `questions`). Never sent.
    internal: dict = field(default_factory=dict, repr=False)


@dataclass
class Models:
    planner: str
    builder: str
    reviewer: str


@dataclass
class LLMs:
    """One client per agent (they may point at different providers)."""

    planner: object
    builder: object
    reviewer: object


@dataclass
class _Attempt:
    files: list[SiteFile]
    check_issues: list[Issue]
    built: SiteFiles
    round: int
    review: Review | None = None
    rejected: bool = False  # AgenTack refused to publish it
    drawn: bool = False  # the drawn-page check (agent/render.py) has looked at it
    doubts: list[str] = field(default_factory=list)  # for the Reviewer: sections that may hold invented facts
    # For the Builder's next round, never a reason for one: what it wrote wrong that code already put right.
    lessons: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.check_issues and self.review is not None and self.review.passed

    @property
    def broken(self) -> int:
        """Issues that block publishing: the site would be drawn broken."""
        return sum(1 for i in self.check_issues if i.category == quality.BROKEN)

    def score(self) -> tuple[int, int, int, int]:
        """Lower is better."""
        if self.review is None:
            return (self.broken, len(self.check_issues), 1, 1000)
        return (self.broken, len(self.check_issues), 0 if self.review.passed else 1, len(self.review.issues))


# Complaints code puts right itself, or that are only nice to have: a photo used twice or not quite the one hoped
# for, a section with little in it, a detail told twice. None of them alone buys a repair round.
_NO_ROUND = re.compile(
    r"\b(?:photo|photos|image|images|picture|pictures|visual|visuals)\b|\btwice\b|\btwo places\b|\brepeat\w*|\bduplicat\w*|also appears|"
    r"\bonly a heading\b|\bno (?:tiles|cards)\b", re.I)


def worth_a_round(issue: Issue) -> bool:
    """Missing or wrong facts, a broken layout, an unsafe page, a refused upload: yes. Looks code can see to: no."""
    if issue.category.strip().lower() in ("broken", "safety", "agentack"):
        return True
    return not _NO_ROUND.search(issue.detail)


def run_pipeline(
    request: str,
    *,
    llm,
    agentack: AgenTackClient,
    models: Models,
    site_id: str | None = None,
    current_files: list[SiteFile] | None = None,
    allow_name: bool = True,
    limits: checks.Limits = checks.ACCOUNT_LIMITS,
    ask: bool = False,
    draft_plan: MasterPlan | None = None,
    answers: list[dict] | None = None,
    images: list | None = None,
    made_up: list[MadeUp] | None = None,
    before_build: Callable[[], str | None] | None = None,
    stock=None,
    draw: Callable[[list[SiteFile], list[str]], list[Issue]] | None = None,
    on_usage: Callable[[str, str, str, dict], None] | None = None,
    changes_only: bool = False,
    fix_changes_only: bool = False,
    screen: Callable[[], Screened] | None = None,
    left_out_pictures: tuple[int, ...] = (0, 0, 0),
    history: str = "",
    by_hand: owner_edits.Edits | None = None,
    base_version: int | None = None,
    repair_seconds: float = REPAIR_SECONDS,
    food_design: bool = False,
) -> Iterator[Event]:
    """Run the whole pipeline.

    `llm` is one client for all agents or an `LLMs`. Pass `site_id` and `current_files` for a
    follow-up (ends in a PUT, or a PATCH for a rename-only message). `allow_name=False` (trial
    keys) never sends a site name on create. `ask=True` (first message of a new chat) lets the
    Planner ask questions; `draft_plan` + `answers` continue after them. `images` are
    (SiteFile, ImageNote) pairs of the person's own images. `before_build` runs once planning is
    done and before building; a code it returns ends the run with failed(code). `stock` (a
    `stock.Stock`) adds stock photos to a new site whose person sent no images. `draw` (usually
    render.check_pages) draws the changed pages of a site we built (one with base.css) in a real
    browser (render.check_and_fix_pages also fixes text colours in code and returns the fixed files); a site
    still drawn broken after the last fix round is published all the same: only safety and AgenTack's rules stop one.
    `on_usage(build id, kind, outcome, {model: token counts})` gets the run's tokens when it ends; the
    outcome is the last event's type, or "error" for a run that didn't get to one. With `changes_only`, a
    Builder call that has current files (a follow-up, a fix round) asks for its changes only (agent/patch.py);
    with `fix_changes_only`, only a fix round does.
    `screen` (agent/screenshots.py, when on) checks this request's uploads before any other model sees them and
    returns the pictures to use; they join `images`. `left_out_pictures` (left out, over the limit, not checked) carries an
    earlier run's counts over a round of questions. `by_hand`: what the owner changed on the live site outside the
    chat; the change keeps it (agent/owner_edits.py). `base_version`: the version `current_files` are; the update is
    refused by AgenTack if the site has another by then. `food_design`: a new site for a food place is drawn by code in the
    handmade design (agent/food/); off, or when that doesn't fit, it is built like any other.
    """
    llms = llm if isinstance(llm, LLMs) else LLMs(llm, llm, llm)
    try:
        if site_id is not None and not images and screen is None and (name := rename_request(request)):
            result = agentack.rename_site(site_id, name)
            yield Event("renamed", {"url": result.url, "site_id": result.site_id, "name": name})
            return
        kind, outcome = "new" if site_id is None else "follow_up", "error"
        done = None if on_usage is None else lambda ident, totals: on_usage(ident, kind, outcome, totals)
        with usage.build(kind, done):
            try:
                for event in _run(
                    request, llms, agentack, models, site_id, current_files, allow_name, limits,
                    ask, draft_plan, answers, images or [], made_up, before_build, stock, draw, changes_only,
                    fix_changes_only, screen, left_out_pictures, history, by_hand, base_version, repair_seconds, food_design,
                ):
                    if event.type in ("questions", "published", "refused", "failed"):
                        outcome = event.type
                    yield event
            except (render.RenderError, LLMError, AgenTackError):
                outcome = "failed"
                raise
    except render.RenderError as exc:
        yield Event("failed", {"code": exc.code})
    except LLMError as exc:  # includes QuotaExhausted -> code "quota_exhausted"
        yield Event("failed", {"code": exc.code})
    except AgenTackError as exc:
        yield _refused_by_agentack(exc)


def _refused_by_agentack(exc: AgenTackError) -> Event:
    """AgenTack's refusal in its own words, in the log and for the page. A full account always has the same code."""
    reason = SITE_CHANGED if exc.code == "site_changed" else clip(exc.message, 500)
    log.warning("pipeline.agentack_refused status=%d code=%s rule=%s reason=%s", exc.status, clip(exc.code, 64),
                clip(exc.reason, 40) or "-", reason or "-")
    data = {"code": clip(exc.about_the_account or exc.code, 64), "status": exc.status}
    return Event("failed", {**data, "reason": reason} if reason else data)


def make_llms(settings, transport=None, bedrock_client=None) -> LLMs:
    """One client per agent: a BedrockClient for an agent whose provider is bedrock, else an LLMClient,
    each from its optional override or the shared LLM settings. `transport` and `bedrock_client` are
    for tests."""

    def client(role: str, endpoint: tuple[str, str] | None = None, *, limits_from: str | None = None):
        if settings.provider(role) == "bedrock":
            from agent.bedrock import BedrockClient

            limits_from = limits_from or role
            return BedrockClient(
                settings.bedrock_region(),
                timeout=settings.llm_timeout_seconds,
                max_tokens=getattr(settings, f"llm_{limits_from}_max_tokens"),
                effort=getattr(settings, f"llm_{limits_from}_effort"),
                structured_output=settings.llm_structured_output == "json_schema",
                client=bedrock_client,
            )
        base_url, api_key = endpoint or settings.llm_endpoint(role)
        return LLMClient(
            base_url,
            api_key,
            timeout=settings.llm_timeout_seconds,
            structured_output=settings.llm_structured_output,
            transport=transport,
        )

    builder = client("builder")
    if fallback_model := settings.llm_model_builder_fallback.strip():
        fallback = client("builder_fallback", settings.builder_fallback_endpoint(), limits_from="builder")
        builder = FallbackLLM(builder, fallback, fallback_model, attempts=settings.llm_builder_attempts)
    return LLMs(client("planner"), builder, client("reviewer"))


def _run(
    request, llms: LLMs, agentack, models, site_id, current_files, allow_name, limits,
    ask, draft_plan, answers, images, made_up, before_build, stock=None, draw=None, changes_only=False,
    fix_changes_only=False, screen=None, left_out_pictures=(0, 0, 0), history="", by_hand=None, base_version=None, repair_seconds: float = REPAIR_SECONDS, food_design=False,
) -> Iterator[Event]:
    follow_up = site_id is not None
    by_hand = by_hand or owner_edits.Edits()
    # The style the site was built in ("" from before styles); None for a new site.
    current_style = styles.of_site(current_files or []) if follow_up else None

    yield Event("planning")
    left_out_count, over_limit, unchecked = (*left_out_pictures, 0, 0, 0)[:3]  # two from before the third
    if screen is not None:
        with _timed("screenshots"):
            screened = screen()
        new = {f.path for f, _ in screened.images}
        images = [i for i in images if i[0].path not in new] + screened.images
        left_out_count, over_limit = left_out_count + screened.left_out, over_limit + screened.over_limit
        unchecked += screened.unchecked
    with _timed("planning"):
        if draft_plan is not None and answers is not None:
            plan = planner.revise(llms.planner, models.planner, request, draft_plan, answers, limits=limits)
        elif ask and not follow_up:
            plan, questions = planner.plan_or_ask(llms.planner, models.planner, request, limits=limits)
            if not plan.refusal.strip() and styles.choose(plan.style, request, None) == "shop" \
                    and not kinds_named(plan, request):
                # A shop whose request names no goods asks what it sells in these first questions, whatever the
                # Planner asked: there is never a second round (the platform can't answer one).
                language = i18n.resolve_language(request, plan.request_language, plan.language)
                questions = with_kinds_question(questions, language, plan.interface_texts)
            if not plan.refusal.strip() and needed(plan.needed_details, request):
                # The site needs a reply, a booking or an address the request doesn't give: always asked.
                language = i18n.resolve_language(request, plan.request_language, plan.language)
                questions = with_contact_question(questions, language, plan.interface_texts)
            if questions and not plan.refusal.strip():
                yield Event("questions", {"questions": questions}, internal={
                    "plan": plan, "images": images, "left_out_pictures": [left_out_count, over_limit, unchecked],
                })
                return
        else:
            plan = planner.plan(llms.planner, models.planner, request, current_files, style=current_style, limits=limits,
                                by_hand=owner_edits.note(by_hand))
    if plan.refusal.strip():
        yield Event("refused", {"reason": clip(plan.refusal, 300)})
        return
    # Code has the last word on the style: an unknown one gets the default, and a follow-up keeps the site's
    # own unless the person asked for another look.
    plan = plan.model_copy(update={"style": styles.choose(plan.style, request, current_style)})
    # A site in the handmade food design keeps it (its own base.css included), unless another look is asked for.
    food_css = food_build.design_css(current_files or []) if follow_up else None
    if food_css is not None and not plan.style and styles.asks_new_look(request):
        plan = plan.model_copy(update={"style": "local"})
    restyle = follow_up and plan.style != current_style
    food_css = None if restyle else food_css
    lacks: list[str] = []  # what a new site needs and the person didn't give: "contact", "address"
    no_hours = False  # a new site whose owner gave none: none is written, and nobody is sent back to write them
    said: str | None = None  # a new site's request and every answer: a shop's tiles name their kinds from these
    if not follow_up:
        said = "\n".join([request, *(a["answer"] for a in _answers(answers))])
        first_plan = plan  # with every fact of the owner's: the steps below may take some out of the plan
        plan = structure.scrub_plan(plan, said)
        plan = claims_fix.soften_plan(plan, said)  # never tell the Builder to write what the checks refuse
        plan = planner.without_invented_people(plan, said)
        plan = mood.warm_plan(plan, said)  # a cafe or a party at home is not a dark page
        plan = planner.without_brand_name(plan, said)  # never "Telegram Trading", nor "Openss" from @openss
        lacks = needed(plan.needed_details, said)
        if "address" in lacks and any(a.get("own") and a.get("id") == "details" for a in _answers(answers)):
            # They answered the question; whether it held an address is seen on the finished pages.
            lacks_told = [k for k in lacks if k != "address"]
        else:
            lacks_told = lacks
        if "contact" in lacks:
            plan = dead_ends.without_contact_pages(plan, said)
        if lacks_told:
            plan = plan.model_copy(update={"content_notes": f"{plan.content_notes}\n{_NOT_GIVEN[tuple(lacks_told)]}".strip()})
        no_hours = not hours.gave(said)
        if no_hours:
            plan = plan.model_copy(update={"content_notes": f"{plan.content_notes}\n{_NO_HOURS}".strip()})
        if plan.style == "shop":
            skipped = kinds_skipped(_answers(answers))
            plan = pages.plan_shop_pages(plan, said, catalogue_of(plan, said, skipped))
            plan = plan.model_copy(update={"photo_queries": shop_queries(plan, said, skipped)})
        plan = pages.plan_site_pages(plan, said, guest=limits.kind == "trial")
    if before_build is not None and (code := before_build()):
        yield Event("failed", {"code": code})
        return
    yield Event("plan", _plan_event(plan))
    name = site_name(plan.site_name) if allow_name and not follow_up else None
    # The person's new pictures (never a logo), each asked once whether it is about this business. One that isn't
    # keeps its file, stays out of the hero, gets no section of its own, and is named in the closing message
    # (details.picture_line): it is never dropped without a word. Nor does it, or a picture that is mostly text,
    # count as a photo for the first screen: the site gets stock photos as if the person had sent none.
    own = [f for f, n in images if n.role.strip().lower() != "logo"]
    off: set[str] = set()
    if own:
        with _timed("picture_fit"):
            fits_site = picture_checker(llms.reviewer, models.reviewer, plan.summary or plan.site_name)
            off = {f.path for f in own if not fits_site(base64.b64decode(f.content))}
        if off:
            log.info("pipeline.unfit_pictures count=%d", len(off))
    not_hero = off | quality.heavy_images(own)
    own_photos = any(f.path not in not_hero for f in own)
    # What the person wrote, answers included: the facts a new site may state (numbers, addresses).
    given = "\n".join([request, *(a["answer"] for a in _answers(answers) if a.get("own"))])
    food, food_built, food_reader, begun = None, None, None, False
    if food_design and not follow_up and food_build.wanted(plan):
        yield Event("building")
        begun = True
        food_reader = invented.Checker(llms.builder, models.builder, f"{history}\n{given}".strip(), plan.site_name, {},
                                       backup=(llms.reviewer, models.reviewer), readings=2)

        def read(files: list[SiteFile]) -> list[SiteFile]:
            with _timed("fact_check"):
                files = food_reader.clean(files)[0]
            files = wording.strip_claims(orders.clean(files, given, [], {}, plan.site_name), given, headings=True)[0]
            return files if hours.gave(f"{history}\n{given}\n{said}") else hours.only_given(files, f"{history}\n{given}\n{said}", {})[0]

        owner_said = facts.collect(first_plan, given)
        food = food_build.FoodSite(
            llms.builder, models.builder,
            plan.model_copy(update={"owner_facts": [v for f in owner_said if (v := facts.for_visitors(f, plan.language, plan.request_language or plan.language, orders.makes_sites(given))) is not None]}),
            request, said, guest=limits.kind == "trial", limits=limits, clean=read, owner=owner_said, images=images, leave_out=off,
            stock=None if own_photos else stock, exactly=dish_checker(llms.reviewer, models.reviewer, f"{plan.site_name}: {plan.summary}"),
            fits=photo_checker(llms.reviewer, models.reviewer, plan.summary or plan.site_name, language=plan.language, mood=plan.tone, no_faces=True),
            agrees=scene_checker(llms.reviewer, models.reviewer), eyes=(llms.reviewer, models.reviewer),
        )
        try:
            with _timed("food"):
                food_built = food.first()
            images = food.images
            off = food.unshown  # every other one is on the pages
            food_reader.fine |= {w for text in food.labels().values() for w in text.split("\n")}
            plan = plan.model_copy(update={"style": "local", "pages": food.pages(plan), "color_palette": food.colours(), "typography": food.typefaces()})
        except food_build.NotThisDesign as exc:
            log.info("food.not_used reason=%s", exc)
            food = None
        except LLMError as exc:  # no content that fits: the site is built like any other
            log.warning("food.not_used reason=%s", exc.code)
            food = None
        except (ValueError, OSError) as exc:  # a text the design can't take
            log.warning("food.not_used reason=%s", type(exc).__name__)
            food = None
    if food is None and stock is not None and not follow_up and not own_photos and plan.photo_queries:
        with _timed("stock"):
            # A shop's searches are the store and then one per kind of thing sold: those kinds are what a photo
            # may show, so a clothes rack on a grocery's site is turned down (in code by its tags, then by the model).
            shop = plan.style == "shop"
            kinds = plan.photo_queries[:stock_photos.MAX_STOCK] if shop else []
            fits = photo_checker(llms.reviewer, models.reviewer, plan.summary or plan.site_name, categories=kinds,
                                 language=plan.language, mood=plan.tone, owner_said=said or request)
            queries = plan.photo_queries[:stock_photos.MAX_STOCK if shop else stock_photos.MAX_SITE]
            roles: list[str] = []
            if shop and len(queries) < stock_photos.MAX_STOCK and any(_ABOUT_PAGE.search(p.path) for p in plan.pages):
                # One more search for the About page's first section, within the limit: the store's search again
                # (a photo already taken is skipped, so it finds the next one).
                roles = [""] * len(queries) + ["stock photo for the About page's first section"]
                queries = [*queries, queries[0]]
            images = [*images, *stock.photos(queries, limits, [f for f, _ in images], fits=fits, categories=kinds,
                                             summary=plan.summary, roles=roles, shop=shop, workers=4,
                                             bright=plan.style != "event" and not _dark_page(plan),
                                             asked=said or request)]

    # A change to a live site: what the person said may go, and what they changed there by hand and this doesn't touch.
    asked = keep.Asked(request, plan)
    guard = owner_edits.Guard(by_hand, list(current_files or []) if follow_up else [], asked, plan.owner_texts_asked)
    if told := guard.told():
        plan = plan.model_copy(update={"content_notes": f"{plan.content_notes}\n{told}".strip()})
        made_up = owner_edits.without_old_made_up(made_up or [], current_files or [])
        log.info("pipeline.by_hand texts=%d deleted=%d files=%d", len(guard.written), len(guard.deleted), len(by_hand.files))
    their_files = {f.path for f in guard.carried}
    # Binary files ride along unchanged: the site's current ones, replaced or joined by new images.
    image_files = [f for f, _ in images]
    notes = [n for _, n in images]
    new_paths = {f.path for f in image_files}
    carry = [f for f in current_files or [] if (f.encoding == "base64" or f.path in their_files) and f.path not in new_paths] + image_files
    # The starter design system: every new site gets it; an existing site keeps it up to date if it has it.
    own_base = next((f for f in current_files or [] if f.path == autofix.BASE_CSS and f.path in by_hand.files), None)
    if food is not None:  # its own design, written with its pages
        pass
    elif food_css is not None:
        carry = [f for f in carry if f.path != autofix.BASE_CSS] + [own_base or food_css]
    elif own_base is not None and not restyle:  # the owner changed it: theirs stays
        carry = [f for f in carry if f.path != autofix.BASE_CSS] + [own_base]
    elif not follow_up or any(f.path == autofix.BASE_CSS for f in current_files or []):
        carry = [f for f in carry if f.path != autofix.BASE_CSS] + [base_css(plan.style, 3 if not follow_up or restyle or styles.asks_new_look(request) else styles.look_of(current_files or []))]
    carry_paths = {f.path for f in carry}
    # Our own sites (with base.css) are drawn in a browser before publishing; the person's own uploaded
    # sites are theirs, so only the static checks look at those.
    ours = food is not None or any(f.path == autofix.BASE_CSS for f in carry)
    before = {f.path: f.content for f in current_files or [] if f.encoding == "utf8"}
    heavy = quality.heavy_images(carry)
    notes = [_role_note(n, heavy, off) for n in notes]
    # Stock photos whose own search was not the first screen's, when that one found nothing that fits.
    not_first = {n.path for n in notes if stock_photos.NOT_FIRST in n.role}
    alts = {n.path: n.alt for n in notes if n.alt}
    if not follow_up:  # settled now that the photos are known (agent/look.py)
        opening = [n for n in notes if n.role.strip().lower() != "logo" and n.path not in heavy | off | not_first and not n.small]
        plan = plan.model_copy(update={"first_screen": look.choose_first_screen(plan.first_screen, plan.style, opening)})
        log.info("pipeline.first_screen opens=%s photos=%d", plan.first_screen, len(notes))
    wanting = False  # the Builder's pages asked visitors to get in touch, or promised a contact, and there is none

    photos_found: dict[str, bytes | None] = {}  # one search per product and build, whatever is judged or published

    def product_photos(wanted, skip):
        new = [w for w in wanted if w[0] not in photos_found]
        if new:
            found = stock.products(new, lambda name: product_checker(llms.reviewer, models.reviewer, name), skip=skip, asked=given)
            photos_found.update({name: data for (name, _), data in zip(new, found)})
        return [photos_found[name] for name, _ in wanted]

    def as_published(files: list[SiteFile]) -> list[SiteFile]:
        """A new site of ours as code will finish it: what the checks and the Reviewer judge, and what goes out."""
        if not ours or follow_up or food is not None:
            return files
        files = pages.no_stub_sections(pages.no_untold_times(files, given))
        files = pages.no_repeat_visit(pages.lean_home(pages.short_list(pages.only_planned(files, plan))))
        if stock is not None and plan.sells_items and not own_photos:
            def find(name: str, query: str):
                return None

            find.many = product_photos
            with _timed("products"):
                files = goods.place(files, plan, given, find)
        return files

    def drawn_issues(attempt: "_Attempt") -> list[Issue]:
        """The drawn-page check for the pages this build changed (all of them on a new site)."""
        attempt.drawn = True
        if draw is None or not ours:
            return []
        changed = [
            f.path for f in as_published(attempt.files)
            if f.encoding == "utf8" and checks.extension(f.path) == "html" and before.get(f.path) != f.content
        ]
        if not changed:
            return []
        try:
            view = as_published(attempt.files)
            with _timed("drawing"):
                result = draw(view, changed)
                left = result.issues if isinstance(result, render.Drawn) else result
                fitted = mend.fit_phone(result.files if isinstance(result, render.Drawn) else view, left)
                if left and isinstance(result, render.Drawn) and fitted is not result.files and view == attempt.files:
                    again = draw(fitted, changed)
                    if len(again.issues) < len(left):
                        log.info("pipeline.fitted round=%d before=%d after=%d", attempt.round, len(left), len(again.issues))
                        result = again
        except render.RenderError:  # no browser is no reason to give the person nothing: the other checks still hold
            log.warning("pipeline.not_drawn round=%d", attempt.round)
            return []
        if isinstance(result, render.Drawn):  # render.check_and_fix_pages: colours fixed in code
            if view == attempt.files:
                attempt.files = result.files
            else:  # judged with what code adds: only the style fixes are this version's to keep
                styled = {f.path: f for f in result.files if checks.extension(f.path) == "css"}
                attempt.files = [styled.get(f.path, f) for f in attempt.files]
            if result.fixed:
                log.info("pipeline.contrast_fix round=%d fixes=fixed the colour of %d texts", attempt.round, result.fixed)
            return result.issues
        return result

    # Only the person's own uploads may be a logo; only https addresses they gave may load as pictures.
    logos = quality.logo_paths(notes) | {
        f.path for f in current_files or [] if (f.encoding == "base64" or f.path in by_hand.files) and quality.is_logo_path(f.path)
    }
    uploaded = {f.path for f in carry}
    allowed_urls = frozenset(re.findall(r"https://[^\s\"'<>)]+", request))
    # What they wrote (`given`, above) and, on a change, what the pages already said.
    known = " ".join([given, *(quality.page_text(h) for p, h in before.items() if checks.extension(p) == "html")])
    # WhatsApp's green: only if asked for, now or (a follow-up) before, when the site already has it.
    green = autofix.asks_whatsapp_green(given) or any(
        "button--whatsapp-green" in html for path, html in before.items() if checks.extension(path) == "html"
    )
    # What the owner told us and visitors must be able to read (agent/facts.py). Only on a new site: a change may be
    # asking for one of them to go.
    owner = facts.collect(first_plan, given) if ours and not follow_up else []
    # A change to a live site: what the person said may go, and what they told us that this change doesn't touch.
    live = list(current_files or []) if follow_up else []
    guarded = keep.owner_facts(history, live, asked) if live else owner
    if not follow_up:
        plan = plan.model_copy(update={"headline": orders.asked_headline(given) or wording.headline_without_claims(wording.true_headline(plan.headline, given), given)})
    for_site = [v for f in owner if (v := facts.for_visitors(f, plan.language, plan.request_language or plan.language, orders.makes_sites(given))) is not None]
    plan = plan.model_copy(update={"owner_facts": for_site})

    asked_headline = "" if follow_up else orders.asked_headline(given)
    # The plan's own wording of the request: what of it is an instruction never stands on a page (agent/orders.py).
    told_us = [*plan.must_include, *(s for p in plan.pages for s in p.sections), *(f"{f.said} {f.label}" for f in (plan if follow_up else first_plan).owner_facts)]

    def for_visitors_only(files: list[SiteFile]) -> list[SiteFile]:
        """No instruction from the request, and the headline the person quoted, word for word."""
        return orders.keep_headline(orders.clean(files, given, told_us, food.labels() if food is not None else before, plan.site_name), asked_headline)

    def no_empty_values(files: list[SiteFile]) -> list[SiteFile]:
        return [f.model_copy(update={"content": bare.empty_values(f.content)}) if f.encoding == "utf8" and checks.extension(f.path) == "html"
                and bare.empty_values(before.get(f.path, "")) == before.get(f.path, "") else f for f in files]  # a live page's own dashes stay

    def working_links(files: list[SiteFile]) -> list[SiteFile]:
        if not ours:
            return files
        if not follow_up:
            files = bare.no_made_up_map(files, given, any(f.kind.strip().lower() == "address" for f in first_plan.owner_facts)
                                          or food is not None and bool(food.content.address))  # compared with their words (agent/food/write.grounded)
        return bare.working_links(files, before if follow_up else None)

    def put_back_facts(files: list[SiteFile]) -> list[SiteFile]:
        return facts.restore(files, owner, plan.language, plan.request_language or plan.language, orders.makes_sites(given))[0]

    form_left_out = False

    def code_fixes(files: list[SiteFile], issues: list[Issue]) -> list[SiteFile]:
        """What the checks found and code can put right (agent/mend.py): a paid round is for what needs writing."""
        nonlocal form_left_out
        if food is not None or food_css is not None:  # its pages are code's own, and have none of the usual parts
            return files
        mine = [i for i in issues if i.path and before.get(i.path) != next((f.content for f in files if f.path == i.path), None)]
        files, form = mend.mend(files, mine, logos=logos, uploaded=uploaded, not_hero=heavy | off | not_first,
                                given=None if follow_up else given, allowed=allowed_urls, trial=limits.trial_rules,
                                planned=frozenset(p.path for p in plan.pages), headline=plan.headline, name=plan.site_name)
        form_left_out = form_left_out or form
        return files

    def whole(files: list[SiteFile], was: list[SiteFile] | None = None, put_back: bool = True) -> list[SiteFile]:
        """After words were taken out: no bare section, no empty label, and every fact of the owner's in its place.
        On a change only a page that lost something since `was` is touched."""
        if not ours:
            return files
        old = {f.path: f.content for f in was or []}
        files = [f.model_copy(update={"content": bare.settle(f.content)})
                 if f.encoding == "utf8" and checks.extension(f.path) == "html"
                 and (not follow_up or bare.count(f.content) > bare.count(old.get(f.path, f.content))) else f for f in files]
        return put_back_facts(files) if put_back else files

    # Pages and styles the AI left as the owner made them, and faults the live site has already: no reason for a round.
    live_issues = {(i.path, re.sub(r"\d+", "#", i.detail)) for i in _static_issues(live, limits, allowed_urls, logos, uploaded)} if by_hand else set()

    their_fonts = not ours and bool(by_hand.files)  # a site its owner made: plain system fonts are their choice

    def not_theirs(found: list[Issue]) -> list[Issue]:
        return [i for i in found if (i.path, re.sub(r"\d+", "#", i.detail)) not in live_issues
                and not (their_fonts and i.detail.startswith(quality.NO_FONT))] if by_hand else found

    shown = owner_edits.brief([f for f in current_files or [] if f.path not in new_paths], their_files) + image_files if current_files else None

    def do_review(attempt: _Attempt) -> Review:
        with _timed("reviewing"):
            return reviewer.review(
                llms.reviewer, models.reviewer, request, plan, food_build.without_css(owner_edits.brief(as_published(attempt.files), their_files)), follow_up,
                made_up=attempt.built.made_up, images=[n for n in notes if n.path not in misplaced], restyle=restyle, doubts=attempt.doubts, limits=limits,
                asked=issues if attempt.round else None, design=food.review_note() if food is not None else food_build.REVIEW_NOTE if food_css is not None else "",
            )

    def put_right(attempt: _Attempt) -> None:
        reworded(attempt)
        attempt.files = guard.restore(attempt.files)

    def reworded(attempt: _Attempt) -> None:
        """What the Reviewer only wants said differently, said so here: free, and nothing else on the page moves."""
        # Words the person put in quotes stay as they are, whatever the Reviewer thinks of them.
        attempt.review.not_given = [n for n in attempt.review.not_given if not orders.spoils(n, given)]
        theirs = [i for i in attempt.review.issues if i.category.strip().lower() != "safety" and orders.spoils(i, given)]
        if theirs:
            attempt.review.issues = [i for i in attempt.review.issues if i not in theirs]
            attempt.review.passed = attempt.review.passed or not attempt.review.issues
        if no_hours and "hours" in plan.useful_details:  # the owner gave none: the answer after the build asks for them, and no paid round does
            attempt.review.issues = [i for i in attempt.review.issues if i.category.strip().lower() == "safety" or not hours.about(i.detail)]
            attempt.review.passed = attempt.review.passed or not attempt.review.issues
        if ours and not follow_up and details.unreachable(f"{request}\n{given}", first_plan.owner_facts, plan.site_name):
            # No contact was given, so none can be missing. (A live build paid 20 cents for "phone and mailto links prominent".)
            attempt.review.issues = [i for i in attempt.review.issues if i.category.strip().lower() == "safety" or not _ABOUT_REACHING.search(i.detail)]
            attempt.review.passed = attempt.review.passed or not attempt.review.issues
        # What it found invented is corrected where it stands. One that can't be placed is never worth a round.
        found = [n for n in attempt.review.not_given[:12] if not dead_ends.may_stay(n.words)]
        shown = attempt.files
        if found:
            attempt.files, done = wording.take_out(attempt.files, found, known, guarded)
            log.info("pipeline.not_given round=%d texts=%d of=%d", attempt.round, done, len(found))
        before_issues = attempt.review.issues
        # A sentence just put right is no longer an issue. (A live invitation paid for a round to fix three of them.)
        attempt.review.issues = [i for i in before_issues if i.category.strip().lower() == "safety"
                                 or not wording.already_right(shown, attempt.files, i)]
        attempt.review.passed = attempt.review.passed or not attempt.review.issues
        before_issues = attempt.review.issues
        if not before_issues:
            attempt.files = whole(attempt.files, shown)
            return
        attempt.files, left = wording.apply(attempt.files, before_issues, known, guarded)
        attempt.files, left = wording.settle(attempt.files, left, known, guarded)
        attempt.files = whole(attempt.files, shown)
        if ours and not follow_up:  # nothing empty is left after `whole`
            left = [i for i in left if i.words.strip() or not _EMPTY_PART.search(i.detail)]
        if len(left) < len(before_issues):
            log.info("pipeline.worded round=%d texts=%d left=%d", attempt.round, len(before_issues) - len(left), len(left))
            attempt.review.issues, attempt.review.passed = left, not left

    def safety_refused(attempt: _Attempt) -> bool:
        """True only if the Reviewer flagged `safety` and a second, narrow check agrees.
        Otherwise the flagged issues become ordinary ones for the fix rounds."""
        flagged = [i for i in attempt.review.issues if i.category.strip().lower() == "safety"]
        if not flagged:
            return False
        # An error here fails the build like any LLM error: nothing is published either way.
        with _timed("safety"):
            check = reviewer.confirm_unsafe(llms.reviewer, models.reviewer, request, attempt.files, flagged)
        log.info("pipeline.safety flagged=%d confirmed=%s", len(flagged), check.unsafe)
        if check.unsafe:
            return True
        for i in flagged:
            i.category = "other"
        return False

    live_faults: dict[str, list[Issue]] = {}  # page -> the serious faults it has now, looked up once

    def faults_now(paths: list[str]) -> list[Issue]:
        if "" not in live_faults:
            live_faults[""] = keep.serious([*checks.incomplete(live), *checks.check_site(live, limits, allowed_urls), *quality.check_quality(
                live, logos=logos, uploaded=uploaded, request=None, before={}, not_hero=set())])
        new = [p for p in paths if p in before and p not in live_faults]
        if new and draw is not None and ours:
            live_faults.update({p: [] for p in new})
            try:
                result = draw(live, new)
            except render.RenderError:
                result = []
            for i in result.issues if isinstance(result, render.Drawn) else result:
                live_faults.setdefault(i.path, []).append(i)
        return [i for found in live_faults.values() for i in found]

    def harm(attempt: _Attempt) -> tuple[list[tuple[str, str]], list[Issue]]:
        """What this version would take from the live site unasked, and the serious faults it would bring (agent/keep.py)."""
        if not live:
            return [], []
        bad = keep.serious([*checks.check_site(attempt.files, limits, allowed_urls), *(i for i in attempt.check_issues if i.category == quality.BROKEN)])
        if bad:
            bad = keep.new_faults(bad, faults_now(sorted({i.path for i in bad if i.path and i.category == quality.BROKEN})))
        by_owner = [("fact", w.text) if what == "gone" else ("back", w.was) for what, w in guard.missing(attempt.files)]
        return [*by_owner, *keep.lost(live, attempt.files, asked, guarded)], bad

    checker = food_reader or invented.Checker(llms.builder, models.builder, f"{history}\n{known}".strip(), plan.site_name, before, backup=(llms.reviewer, models.reviewer), readings=1 if follow_up else 2)

    # New sites in the usual design: each photo beside words about what it shows, and nothing said twice in one section.
    places = beside.Checker(llms.reviewer, models.reviewer, given, alts) if ours and not follow_up and food is None and any("images/stock-" in p for p in alts) else None
    misplaced: set[str] = set()

    def in_place(files: list[SiteFile], wrong: set) -> list[SiteFile]:
        files, n = beside.without(files, wrong)
        if n:
            written = " ".join(f.content for f in files if f.encoding == "utf8")
            gone = {p for _, p in wrong if p not in written}
            misplaced.update(gone)
            files = [f for f in files if f.path not in gone]
            log.info("pipeline.photos_out_of_place photos=%d", n)
        return files

    def once(files: list[SiteFile]) -> list[SiteFile]:
        if not ours or follow_up or food is not None:
            return files
        files, n = repeats.once(files, owner, plan.site_name)
        if n:
            log.info("pipeline.said_twice texts=%d", n)
            files = working_links(whole(files, put_back=False))
        return files

    told_little = (ours and not follow_up and food is None and not own_photos and (plan.request_language or plan.language) == plan.language
                   and unnamed.few_facts(given, plan.site_name, first_plan.owner_facts))

    def only_theirs(files: list[SiteFile], round_: int) -> list[SiteFile]:
        """The site without what the owner never said (agent/invented.py): each sentence read once per build."""
        nonlocal stopped
        if not ours:
            return files
        try:
            with _timed("fact_check"), usage.finishing() if stopped else nullcontext(), ThreadPoolExecutor(max_workers=1) as pool:
                looked = pool.submit(contextvars.copy_context().run, places.misfits, files) if places is not None else None  # beside it: no second wait
                clean, n = checker.clean(files)
                wrong = looked.result() if looked is not None else set()
        except LLMError as exc:
            log.warning("pipeline.limit at=fact_check code=%s", exc.code)
            stopped = True
            return files
        if n:
            log.info("pipeline.invented round=%d texts=%d", round_, n)
        if wrong:
            clean = in_place(clean, wrong)
        if told_little:  # no list of services or goods where the owner named none
            clean, unnamed_ = unnamed.without(clean, f"{request}\n{given}")
            if unnamed_:
                log.info("pipeline.never_named round=%d items=%d", round_, unnamed_)
                n += unnamed_
        if n or wrong:
            clean = working_links(whole(clean, files))
        return once(clean)

    started = time.monotonic()
    stopped = False  # a limit or a failed call once a page exists: nothing more is bought, the best page is published
    attempts: list[_Attempt] = []
    issues: list[Issue] = []
    # The language the person writes in: the checks and the review reach them as a plain line in it.
    talk_language = i18n.resolve_language(request, plan.request_language, plan.language)
    base = shown
    rounds = 0
    repaired: _Attempt | None = None  # the attempt a fix round starts from
    while True:
        if rounds == 0:
            if not begun:
                yield Event("building")
        else:
            yield Event("fixing", {"n_issues": len(issues), "round": rounds})
        built = None
        try:
            with _timed("building"):
                built = yield from _build_streaming(
                  (lambda on_file: food.again(issues) if rounds else food_built) if food is not None else lambda on_file: builder.build(
                      llms.builder, models.builder, plan, request, issues, base,
                      limits=limits, images=[n for n in notes if n.path not in misplaced], made_up=made_up, on_file=on_file, base_css=ours, restyle=restyle,
                      changes_only=changes_only or food_css is not None or (fix_changes_only and rounds > 0),
                      previous=repaired.built if repaired else None, design=food_build.CHANGE_NOTE if food_css is not None else "",
                  ),
                  rounds,
              )
        except LLMError as exc:
            if not attempts:  # no page yet: there is nothing to give
                raise
            log.warning("pipeline.limit at=building round=%d code=%s", rounds, exc.code)
            stopped, attempt = True, attempts[-1]
        if built is not None:  # a round the limit stopped adds no version: the choice below takes the earlier one
            if rounds >= MAX_FIX_ROUNDS and not follow_up and (shut := cutoff.closed(built.files, plan.site_name)) != built.files:
                log.warning("pipeline.cut_off_closed round=%d", rounds)  # no round left to ask for it again
                built = built.model_copy(update={"files": shut})
            # Before the clean-up as well, which writes the share card and the like from the pages' own words.
            start = guard.restore([f for f in built.files if f.path not in carry_paths and f.encoding == "utf8"] + [f for f in carry if f.path not in misplaced])
            files = no_empty_values(for_visitors_only(start))
            files, fixed = autofix.autofix_food(
                files, site_name=plan.site_name, logos=logos, uploaded=uploaded, language=plan.language, alts=alts,
                allow_svg="svg" in limits.extensions and share.FAVICON not in by_hand.gone, allow_scripts=not limits.trial_rules,
            ) if food is not None or food_css is not None else autofix.autofix(
                files, site_name=plan.site_name, logos=logos, uploaded=uploaded, language=plan.language,
                allow_svg="svg" in limits.extensions and share.FAVICON not in by_hand.gone, allow_scripts=not limits.trial_rules, whatsapp_green=green,
                heavy=heavy, given=given, off=off, said=said, not_first=not_first, no_contact="contact" in lacks,
                headline=plan.headline, alts=alts, keep_fonts=their_fonts, first_screen=plan.first_screen,
            )
            files = working_links(files)  # after the clean-up, which names sections of its own
            files = guard.restore(guard.uncleaned(files, start)) if by_hand else files
            wanting = wanting or bool({autofix.NOTES_OUT, autofix.REQUESTS_OUT} & set(fixed))
            if not follow_up:
                files = orders.keep_headline(facts.by_appointment(wording.true_headlines(files, given), given), asked_headline)
            if fixed:
                log.info("pipeline.autofix round=%d fixes=%s", rounds, ";".join(fixed))
            yield Event("preview", {"round": rounds}, files=files)

            yield Event("checking")
            # As the Builder wrote them: a fix in code must never hide that a file stops part-way.
            cut_off = checks.incomplete([f for f in built.files if f.path not in carry_paths])
            if not cut_off:
                wrong = checks.check_site(files, limits, allowed_urls) + quality.text_heroes(files, heavy | off) + quality.check_quality(
                    files, logos=logos, uploaded=uploaded, request=None if follow_up else given, before=before, not_hero=heavy | off | not_first)
                if ours and not follow_up:
                    wrong += structure.review_unmentioned(files, given)[0]
                if wrong := not_theirs(wrong):
                    fixed_files = guard.restore(code_fixes(files, wrong))
                    if fixed_files != files:
                        log.info("pipeline.mended round=%d issues=%d", rounds, len(wrong))
                        files = fixed_files
            found = [*cut_off]
            found += checks.check_site(files, limits, allowed_urls)
            found += quality.text_heroes(files, heavy | off)
            found += [
                i for i in quality.check_quality(
                    files, logos=logos, uploaded=uploaded, request=None if follow_up else given, before=before,
                    not_hero=heavy | off | not_first,
                ) if i not in found
            ]
            doubts: list[str] = []
            lessons: list[Issue] = []
            if ours:
                files = files if cut_off else only_theirs(files, rounds)
                claims = quality.unprovided_claims(files, given, before)
                if claims:  # a sentence or two: reworded by the small model, not by rewriting the site
                    try:
                        with _timed("rewording"):
                            files, n = reword.reword(llms.reviewer, models.reviewer, files, given, before)
                    except LLMError as exc:  # what stays is cut below
                        log.warning("pipeline.limit at=rewording code=%s", exc.code)
                        stopped, n = True, 0
                    log.info("pipeline.reworded round=%d texts=%d", rounds, n)
                    claims = quality.unprovided_claims(files, given, before) if n else claims
                    if claims:  # what rewording couldn't save goes: one sentence less, not a round more
                        files, cut = wording.strip_claims(files, known, headings=True)
                        if not follow_up and not asked_headline and (told := wording.true_h1(files, known, plan.site_name)) != files:
                            files, cut = told, cut + 1
                        if cut:
                            log.info("pipeline.claims_cut round=%d texts=%d", rounds, cut)
                            claims = quality.unprovided_claims(files, given, before)
                files = whole(files, files, put_back=False)
                found += claims
                found += [i for i in structure.footer_pages_problems(files) if i not in found]
                style = styles.of_site(files)
                if style:
                    found += [i for i in structure.contact_problems(files) if i not in found]
                    found += [i for i in structure.order_band_problems(files, style) if i not in found]
                    found += [i for i in structure.section_visual_problems(as_published(files), style) if i not in found]
                    found += [i for i in structure.band_repeat_problems(files) if i not in found]
                    # What autofix put right (steps as products, tiles in classes of its own, invented kinds, a picture
                    # twice on a page): these only teach the next round, never make one.
                    written = [f for f in built.files if f.encoding == "utf8"]
                    lessons = structure.steps_as_products(written) + structure.tile_class_problems(written)
                    lessons += structure.picture_problems(written)
                    if said is not None and style == "shop":
                        lessons += structure.unnamed_tile_problems(written, said, plan.site_name)
                if style == "shop" and not follow_up:
                    found += [i for i in pages.thin_page_problems(files) if i not in found]
                if not follow_up:  # on a follow-up nothing is questioned: the person may be asking for exactly that
                    unmentioned, doubts = structure.review_unmentioned(files, given)
                    found += [i for i in unmentioned if i not in found]
                # After the checks: a phone number put back in code is no reason to ask the Builder for an order band.
                files = put_back_facts(files)
            files = guard.restore(files)
            if ours and follow_up:
                files = section_styles.keep(files, before) if not restyle else files
                found += section_styles.unstyled(files, before)
            found = [*not_theirs(found), *guard.issues(files)]
            attempt = _Attempt(files, found, built, rounds, doubts=doubts, lessons=lessons)
            if all(i.category == "quality" for i in found):
                # Drawn with the other complaints still open too, so one fix round hears them all: a live build spent
                # both rounds on code checks and only then learnt that a caption was cut off. A site with missing or
                # cut-off files is not worth drawing yet.
                attempt.check_issues = found + [i for i in drawn_issues(attempt) if i not in found]
            attempts.append(attempt)
            yield Event("checks", progress("problems", attempt.check_issues, talk_language))
            if not attempt.check_issues:
                yield Event("reviewing")
                try:
                    try:
                        attempt.review = do_review(attempt)
                    except LLMError as exc:  # it answered with nonsense twice: one fresh try before a finished site is thrown away
                        if exc.code != "llm_invalid_output":
                            raise
                        log.warning("pipeline.review_again round=%d", attempt.round)
                        attempt.review = do_review(attempt)
                except LLMError as exc:  # no answer: the choice below asks once more before anything is published
                    log.warning("pipeline.limit at=review round=%d code=%s", attempt.round, exc.code)
                    stopped = True
                if attempt.review is not None:
                    if safety_refused(attempt):
                        yield Event("refused", {"reason": i18n.text("refused", i18n.resolve_language(request, plan.request_language, plan.language), plan.interface_texts)})
                        return
                    put_right(attempt)
                    yield Event("review", _review_event(attempt, talk_language))

        if attempt.ok:
            chosen = attempt
            if any(harm(chosen)):  # an earlier version that harms nothing is the better one
                safe = [a for a in attempts if a is not chosen and a.review is not None and not a.rejected and not any(harm(a))]
                chosen = min(safe, key=_Attempt.score, default=chosen)
        elif (rounds < MAX_FIX_ROUNDS and not stopped and time.monotonic() - started < repair_seconds
              and (follow_up or any(worth_a_round(i) for i in (attempt.check_issues or attempt.review.issues or [_vague_fail()])))):
            issues = attempt.check_issues or attempt.review.issues or [_vague_fail()]
            if not (changes_only or fix_changes_only):  # lessons are for a whole rewrite: code already put them right
                issues = [*issues, *(i for i in attempt.lessons if i not in issues)]
            log.info("pipeline.round_needed round=%d why=%s", rounds + 1,
                     ",".join(sorted(f"{i.category}:{i.path or 'site'}" for i in issues))[:300])
            base, rounds, repaired = attempt.files, rounds + 1, attempt  # with the colours the drawn check fixed
            continue
        else:
            # Only two things stop a site now: what AgenTack would refuse, and safety. Whatever else is left, the best
            # version is published: nobody waits and gets nothing over a complaint about looks or wording. (A change that
            # would harm a live site is stopped below.)
            log.info("pipeline.cap_reached attempts=%d", len(attempts))
            open_ones = [a for a in attempts if not a.rejected]
            # A home page that stops part-way is no page. A reviewed version goes before one nobody has seen.
            open_ones = [a for a in open_ones if not any(i.path == "index.html" for i in checks.incomplete(a.built.files))] or open_ones
            for a in open_ones:
                if not a.drawn:
                    a.check_issues = a.check_issues + [i for i in drawn_issues(a) if i not in a.check_issues]
            open_ones.sort(key=lambda a: (any(harm(a)), stopped and a.review is None, *a.score(), -attempts.index(a)))
            chosen = next((a for a in open_ones if not checks.upload_problems(a.files, limits)), None)
            if chosen is None:
                yield _against_the_rules(next(p for a in open_ones for p in checks.upload_problems(a.files, limits)), limits)
                return
            if not follow_up and (shut := cutoff.closed(chosen.files, plan.site_name)) != chosen.files:
                log.warning("pipeline.cut_off_closed round=%d", chosen.round)
                chosen.files = whole(shut)
            if chosen.check_issues:
                log.warning("pipeline.published_with n=%d broken=%d", len(chosen.check_issues), chosen.broken)
            if chosen.review is None:
                # Never publish anything the Reviewer has not seen (safety gate).
                yield Event("reviewing")
                with usage.finishing():  # the safety gate, limit or not; without an answer nothing is published
                    chosen.review = do_review(chosen)
                if safety_refused(chosen):
                    yield Event("refused", {"reason": i18n.text("refused", i18n.resolve_language(request, plan.request_language, plan.language), plan.interface_texts)})
                    return
                put_right(chosen)
                yield Event("review", _review_event(chosen, talk_language))

        left_out = False
        if ours and not follow_up and plan.style == "portfolio" and not chosen.rejected:
            # The one removal in code (agent/structure.py): a work list when the person named no work at all.
            trimmed = [f.model_copy(update={"content": structure.drop_unnamed_work(f.content, given, plan.site_name)})
                       if f.encoding == "utf8" and checks.extension(f.path) == "html" else f for f in chosen.files]
            if [f.content for f in trimmed] != [f.content for f in chosen.files]:
                log.info("pipeline.work_list_left_out")
                chosen.files, left_out = trimmed, True
        no_products = False
        removed_pages: list[str] = []
        if ours and not follow_up and plan.style == "shop" and not chosen.rejected:
            # A product list the person named nothing of is made up: it goes, and the details line asks for products.
            # A page left with nothing but its heading and contact details goes, with every link to it.
            trimmed, dropped, pages_gone = structure.drop_unnamed_products_site(chosen.files, given, plan.site_name)
            if dropped:
                log.info("pipeline.product_list_left_out pages_removed=%s", ",".join(pages_gone) or "-")
                # Now a shop without products: its home page gets the order band (agent/autofix.add_order_band).
                trimmed = [f.model_copy(update={"content": autofix.new_tab_links(
                    autofix.add_order_band(f.content, f.path, plan.language, plan.style))})
                    if f.path == "index.html" and f.encoding == "utf8" else f for f in trimmed]
                chosen.files, no_products = trimmed, True
                removed_pages += pages_gone
        if ours and not follow_up and plan.style == "shop" and not chosen.rejected:
            trimmed, thin = pages.drop_thin_pages(chosen.files)
            if thin:
                log.info("pipeline.thin_pages_left_out pages=%s", ",".join(thin))
                chosen.files = trimmed
                removed_pages += thin
        if ours:
            # Whatever a round or a review brought back: no promise the owner never made is published.
            was = chosen.files = only_theirs(chosen.files, chosen.round)  # only what is new since: a correction, a headline
            chosen.files, cut = wording.strip_claims(chosen.files, known, headings=True)
            chosen.files = [f.model_copy(update={"content": wording.arranged_once(f.content)})
                            if f.encoding == "utf8" and checks.extension(f.path) == "html" and before.get(f.path) != f.content else f
                            for f in chosen.files]
            chosen.files = whole(chosen.files, was)
            if not follow_up:
                chosen.files = wording.true_headlines(chosen.files, given)
            still = quality.unprovided_claims(chosen.files, given, before)
            if cut or still:
                log.info("pipeline.claims_cut texts=%d left=%d", cut, len(still))
        # The last look at the words: no instruction to us, no label with only a dash.
        was, unsaid = chosen.files, 0
        if ours:  # opening hours nobody gave go
            chosen.files, unsaid = hours.only_given(was, f"{history}\n{given}\n{said or ''}", before)
            if unsaid:
                log.info("pipeline.hours_not_given texts=%d", unsaid)
        chosen.files = working_links(no_empty_values(for_visitors_only(chosen.files)))
        if chosen.files != was:
            chosen.files = whole(chosen.files, was)
        # A new site shows no sample of what its owner didn't give; on a change, the real detail takes the place of an old one.
        if food is not None:  # a part the owner gave nothing for is not there
            pass
        elif ours and not follow_up:
            was = chosen.files
            chosen.files = examples.strip(was, given)
            if chosen.files != was:
                log.info("pipeline.examples_out")
                chosen.files = working_links(whole(chosen.files, was))
            chosen.files = once(chosen.files)
            chosen.files = [f.model_copy(update={"content": look.main_button(f.content)}) if f.encoding == "utf8" and checks.extension(f.path) == "html" else f for f in chosen.files]
        elif follow_up and ours and not restyle and not images and (alone := examples.only_details(chosen.files, before, request)):
            log.info("pipeline.only_details")
            chosen.files = alone
            chosen.built = chosen.built.model_copy(update={"summary": examples.now_told(alone, before) or chosen.built.summary})
        elif follow_up:
            chosen.files = settled if (settled := examples.settle(chosen.files, before, request)) == chosen.files else working_links(settled)
        if ours and unsaid:
            chosen.files = working_links(hours.without_bare_sections(chosen.files))
        chosen.files = as_published(chosen.files)
        if ours and follow_up and not restyle:
            chosen.files = section_styles.keep(chosen.files, before)
        chosen.files = guard.restore(chosen.files)
        # The files exactly as they are about to be sent: colours, trimmed lists and dropped pages came after the checks.
        final = checks.check_site(chosen.files, limits, allowed_urls)
        if ours and final:
            chosen.files = guard.restore(whole(code_fixes(chosen.files, final), chosen.files))
        refused = checks.upload_problems(chosen.files, limits)
        fresh = [i for i in checks.check_site(chosen.files, limits, allowed_urls) if i not in chosen.check_issues]
        if refused or fresh:
            log.warning("pipeline.final_check refused=%d new=%d notes=%s", len(refused), len(fresh),
                        " | ".join(_issue_text(i)[:300] for i in (refused or fresh)[:8]))
        if refused:
            if rounds < MAX_FIX_ROUNDS and not stopped:
                chosen.rejected = True
                issues = [*refused, *(i for i in fresh if i not in refused)]
                base, rounds, repaired = chosen.files, rounds + 1, chosen
                continue
            yield _against_the_rules(refused[0], limits)
            return
        gone, faults = harm(chosen)
        if gone or faults:
            log.warning("pipeline.live_site_kept lost=%s faults=%d notes=%s", ",".join(k for k, _ in gone) or "-", len(faults),
                        " | ".join(_issue_text(i)[:200] for i in faults[:3]))
            yield Event("refused", {"reason": clip(keep.reason(gone, faults, talk_language), 300)})
            return
        lost = facts.missing(owner, chosen.files)
        if lost:
            log.warning("pipeline.facts_missing count=%d kinds=%s", len(lost), ",".join(sorted(f.kind for f in lost)))
        try:
            with _timed("publishing"):
                if follow_up:
                    result = agentack.replace_site(site_id, chosen.files, base_version)
                elif name:
                    try:
                        result = agentack.create_site(chosen.files, name=name)
                    except AgenTackError as exc:
                        if exc.status not in _NAME_REFUSED_STATUSES or exc.about_the_account:
                            raise
                        # Maybe the name, maybe the files: try once without the name, then never again.
                        log.info("pipeline.name_refused code=%s", exc.code)
                        name = None
                        result = agentack.create_site(chosen.files)
                else:
                    result = agentack.create_site(chosen.files)
        except AgenTackError as exc:
            if exc.status == 422 and exc.code not in _UNFIXABLE_422 and not exc.about_the_account and rounds < MAX_FIX_ROUNDS:
                log.warning("pipeline.publish_rejected code=%s rule=%s reason=%s", clip(exc.code, 64), clip(exc.reason, 40) or "-",
                            clip(exc.message, 500))
                chosen.rejected = True
                issues = [Issue(category="agentack", detail=f"Upload rejected ({exc.code}): {exc.message}")]
                base, rounds, repaired = chosen.files, rounds + 1, chosen
                continue
            raise

        # The closing message is in the person's language, which may differ from the site's.
        talk = plan.request_language or plan.language
        if wanting and "contact" not in lacks and not autofix.reachable(f"{request}\n{given}"):
            lacks = ["contact", *lacks]  # the pages wanted one: visitors no longer read so, the owner does
        samples = examples.on_site(chosen.files)  # asked for in one line of their own, on every change until they are real
        real = examples.real_words(chosen.files)
        short = [k for k in details.still_needed(lacks, real) if k not in samples] if ours else []
        told, ready = details.needed_line(short, talk)
        also = [k for k in details.missing(plan.useful_details, real, given, products=no_products) if k not in samples] if ours else []
        if short:  # what the site can't do without comes first, in full; two more at most
            also = [k for k in also if k not in short][:2]
        add = ""
        if left_out:
            add = structure.ask_for_work(talk)
        unshown = sum(1 for f in chosen.files if f.path in off)  # never dropped: kept in the files, named here
        add = " ".join(filter(None, [details.picture_line(unshown, talk), add]))
        add = " ".join(filter(None, [details.left_out_line(left_out_count, over_limit, talk, unchecked), add]))
        built = chosen.built
        shown, sender = examples.line(samples, talk, plan.language)
        ready = [*ready, *sender]
        add = " ".join(filter(None, [told, shown, details.no_form_line(talk) if form_left_out else "", add]))
        while samples and also and len(f"{add} {details.line(also, talk)}") > 355:
            also = also[:-1]  # the examples say most of it: the rest only as far as there is room
        add = " ".join(filter(None, [add, details.line(also, talk)]))
        if ours and not follow_up and details.unreachable(f"{request}\n{given}", first_plan.owner_facts, plan.site_name):
            # Nothing to reach them by: what helps most and a sentence to send, before any other line.
            rest = " ".join(filter(None, [details.picture_line(unshown, talk), details.left_out_line(left_out_count, over_limit, talk, unchecked),
                                          details.no_form_line(talk) if form_left_out else ""]))
            told, ready = details.most_useful(f"{request}\n{given}", plan.style, talk, room=355 - len(rest) if rest else 360)
            add = f"{told} {rest}".strip()
        kept = [m for m in built.made_up if not examples.marked(m.value)]
        built = built.model_copy(update={"made_up": [*examples.told(samples, talk, plan.language), *kept]}) if samples or len(kept) < len(built.made_up) else built
        # What the owner gave and the site doesn't show comes before everything else, with a message that adds it.
        absent, adders = details.not_shown([f.said for f in lost], talk)
        add, ready = " ".join(filter(None, [absent, add])), [*adders, *ready]
        if removed_pages:
            titles = [p.title for p in plan.pages if p.path in removed_pages]
            built = built.model_copy(update={"summary": pages.without_pages(built.summary, titles)})
        about = plan
        if ours and not follow_up:  # the answer says no more of the business than its owner did ("by Dubai's creek, for locals and visitors")
            about = plan.model_copy(update={"summary": _theirs(plan.summary, given)})
            built = built.model_copy(update={"summary": _theirs(built.summary, given)})
        yield Event("summary", summary_event(
            built, about, chosen.files, ask_photos=not follow_up and not own_photos, add=add, ready=ready,
            first=details.own_work_line(given, talk) if not follow_up and not own_photos and any(n.role.startswith("stock photo") for n in notes) else "",
        ))
        yield Event("preview", {"url": result.url, "round": chosen.round})
        yield Event(
            "published",
            {"url": result.url, "site_id": result.site_id, "version": result.version},
            files=chosen.files,
            internal={} if base_version is None else {"owner_edits": by_hand.after(chosen.files).as_dict()},
        )
        return


_ABOUT_REACHING = re.compile(r"\b(?:mailto|tel:|phone|e-?mail|whats ?app|contact (?:details?|links?|info\w*|method|form|button)|call[- ]to[- ]action to (?:call|contact)|way to (?:contact|reach|call))", re.I)


def _theirs(summary: str, given: str) -> str:
    """The summary without the sentences that claim what the person never said."""
    page = lambda s: [SiteFile(path="index.html", content=f"<p>{html_lib.escape(s)}</p>")]  # noqa: E731
    parts = re.findall(r".+?(?:[.!?؟։۔。]+(?=\s|$)|$)\s*", summary or "", re.S)
    return "".join(p for p in parts if not quality.unprovided_claims(page(p), given)).strip()


def _dark_page(plan: MasterPlan) -> bool:
    """The page itself is dark, so a dark photo belongs there."""
    m = next((m for c in plan.color_palette if "background" in c.lower() and (m := re.search(r"#([0-9a-f]{6})\b", c, re.I))), None)
    return bool(m) and sum(int(m[1][i:i + 2], 16) for i in (0, 2, 4)) < 3 * 110


def _static_issues(files: list[SiteFile], limits: checks.Limits, allowed: frozenset[str], logos: set[str], uploaded: set[str]) -> list[Issue]:
    """What the checks in code say of the live site as it is."""
    style = styles.of_site(files)
    return [*checks.check_site(files, limits, allowed), *quality.check_quality(files, logos=logos, uploaded=uploaded, request=None, before={}, not_hero=set()),
            *structure.footer_pages_problems(files), *structure.contact_problems(files), *structure.order_band_problems(files, style),
            *structure.section_visual_problems(files, style), *structure.band_repeat_problems(files)]


# Words of a shop's photo searches that name no kind of goods: the shop itself, its look, its way of selling.
_SHOP_WORDS = frozenset({
    "shop", "shops", "store", "stores", "online", "shopping", "products", "product", "goods", "items", "shelves",
    "shelf", "packaging", "package", "packages", "parcel", "parcels", "counter", "interior", "display", "retail",
    "boutique", "market", "order", "orders", "delivery", "bags", "bag", "flat", "lay", "minimal", "white", "background",
    "small", "local", "corner", "modern", "cozy", "colorful", "colourful", "table", "wooden", "assorted", "various",
    "variety", "mixed", "general", "everyday", "concept", "lifestyle", "curated", "collection", "selection", "telegram",
    "whatsapp", "instagram", "wrapped", "box", "boxes", "paper", "close", "closeup", "view",
})


def kinds_named(plan: MasterPlan, said: str) -> bool:
    """The person's words name what the shop sells: two or more prices, or a word of the Planner's photo searches
    for the kinds (all but the first, the shop's first screen) that isn't a general shop word and comes from them."""
    if styles.sells_goods(said):
        return True
    heard = set(structure._words(said))
    for query in plan.photo_queries[1:]:
        own = [w for w in structure._words(query) if w not in _SHOP_WORDS and len(w) >= 4]
        if any(g.startswith(w[:4]) or w.startswith(g[:4]) for w in own for g in heard if len(g) >= 4 and g not in _SHOP_WORDS):
            return True
    return False


def catalogue_of(plan: MasterPlan, said: str, skipped: bool) -> str:
    """"products", "kinds" or "" (no catalogue page): the Planner's reading of the person's words, which code overrules
    only where it can tell: two or more prices are products, and a skipped question on the goods names none."""
    if styles.sells_goods(said):
        return "products"
    if skipped:
        return ""
    if plan.catalogue in ("products", "kinds"):
        return plan.catalogue
    return "kinds" if kinds_named(plan, said) else ""


def shop_queries(plan: MasterPlan, said: str, skipped: bool) -> list[str]:
    """A shop's photo searches: the first one a shop or goods scene (stock.shop_hero_query); when the person skipped
    the question on what they sell, the grid's searches are general shop photos (stock.GENERAL_SHOP), never kinds the
    Planner chose (a photo of a kind they never named still shows in the grid, with no words on it: carry_block)."""
    queries = [q for q in plan.photo_queries if q.strip()]
    if not queries and not skipped:
        return []
    hero = stock_photos.shop_hero_query(queries[0] if queries else "")
    if skipped and not styles.sells_goods(said):
        general = [q for q in stock_photos.GENERAL_SHOP if q != hero]
        return [hero, *general[:stock_photos.MAX_STOCK - 2]]
    queries = [hero, *queries[1:]]
    if len(queries) > 3:  # a grid of kinds: the one the first screen's search named needs a photo of its own too
        queries += stock_photos.missing_goods(queries, f"{said.replace(plan.site_name or said, ' ')} {queries[0]}")
    return queries[:stock_photos.MAX_STOCK]


# For the Builder (and the Reviewer), when the person gave no way to do what the site asks of its visitors.
_NO_CONTACT = ("Missing: any contact. No sentence, heading or button may ask visitors to reply, ask, call, message, book, "
               "order or RSVP, nor name a host to ask: they have no way to. Leave that part out, and say nothing about what is missing.")
_NO_ADDRESS = "Missing: the address. Don't promise it or say to ask for it; name the place only as the person did."
_NOT_GIVEN = {("contact",): _NO_CONTACT, ("address",): _NO_ADDRESS, ("contact", "address"): f"{_NO_CONTACT} {_NO_ADDRESS}"}
_NO_HOURS = ("The owner gave no opening hours: write no days or times, and no section or list for them. "
             "Their absence is no fault.")
_ABOUT_PAGE = re.compile(r"(?:^|/)about(?:[-_]us)?\.html?$", re.IGNORECASE)


def _answers(answers: list[dict] | None) -> list[dict]:
    """The answers that are answers: words about the questions themselves ("ask in English") are no fact."""
    return [a for a in answers or [] if not (a.get("own") and about_the_questions(a["answer"]))]


def base_css(style: str = "", look: int = 1) -> SiteFile:
    """The base.css of a site in `style` (agent/design/styles); "" is the core alone. `look`: 2 for a new site."""
    return SiteFile(path=autofix.BASE_CSS, content=styles.css(style, look), encoding="utf8")


def _build_streaming(call: Callable, round_: int):
    """Run the Builder in a helper thread and yield a `file` event for each path it starts.

    A generator can't yield from inside the Builder's callback, so the callback puts paths on a
    queue and this generator yields them while the call runs. Returns the call's result.
    """
    items: queue.Queue = queue.Queue()
    done = object()
    outcome: dict = {}

    def target() -> None:
        try:
            outcome["result"] = call(lambda path: items.put(path))
        except BaseException as exc:  # re-raised in the pipeline's thread
            outcome["error"] = exc
        finally:
            items.put(done)

    # The thread gets a copy of this context, so the Builder's tokens count toward this build.
    threading.Thread(target=contextvars.copy_context().run, args=(target,), daemon=True).start()
    while (item := items.get()) is not done:
        if 0 < len(item) <= _MAX_EVENT_PATH and not item.startswith("images/"):
            yield Event("file", {"path": item, "round": round_})
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]


def _plan_event(plan: MasterPlan) -> dict:
    pages = clip_list([p.title or p.path for p in plan.pages], 60, 8)
    style = plan.tone or ", ".join(plan.color_palette[:2])
    return {"summary": clip(plan.summary or plan.site_name, 300), "pages": pages, "style": clip(style, 100)}


def _against_the_rules(issue: Issue, limits: checks.Limits) -> Event:
    """The last check before publishing found what AgenTack would refuse, and no fix round is left. A guest or Free
    account gets the code AgenTack's own refusal has."""
    reason = clip(_issue_text(issue), 500)
    log.warning("pipeline.not_sent reason=%s", reason)
    return Event("failed", {"code": "trial_limit" if limits.trial_rules else "upload_rules", "reason": reason})


def _issue_text(issue: Issue) -> str:
    return f"{issue.path}: {issue.detail}" if issue.path else issue.detail


def _review_event(attempt: _Attempt, language: str = "en") -> dict:
    return {**progress("issues", attempt.review.issues, language), "round": attempt.round}


def progress(field: str, issues: list[Issue], language: str) -> dict:
    """What the person reads of the checks or the review: nothing when all is well, else one plain progress line in
    their language ("Fixing a few details…"). The notes themselves (file names, classes, CSS, line numbers) go to
    the log and to the Builder, never to the person; plain_words is the last guard on the line."""
    if issues:
        log.info("pipeline.%s n=%d notes=%s", field, len(issues), " | ".join(_issue_text(i)[:300] for i in issues[:8]))
    line = plain_words(i18n.text("progress.fixing", language)) if issues else ""
    return {field: [clip(line, 160)] if line else []}


OWN_PHOTOS = {
    "label": "Use my own photos",
    "message": "I've attached my own photos and logo: please use them on the site.",
}


# A summary that tells what a fix round changed ("Two fixes applied: ...", "Fixed: ...") instead of what the site has.
_FIX_REPORT = re.compile(r"^\W*(?:(?:\w+|the) )?(?:fix(?:es|ed)?|issues?|corrections?|corrected|updated|removed)\b", re.I)
_ABOUT_CONTACT = re.compile(r"contact|kontakt|contat|iletişim|rsvp|\breply\b|\bphone\b|e-?mail|whatsapp|\bbook(?:ings?)?\b|կապ|պատասխան|تواصل|للرد|تماس|پاسخ|контакт|связ|ответ", re.I)


def whole_sentences(text: str, room: int) -> str:
    """`text` cut to `room` after a whole sentence; inside one only when even the first is longer."""
    if len(text) <= room:
        return text
    kept = ""
    for sentence in re.findall(r".+?(?:[.!?؟։۔。]+(?=\s|$)|$)\s*", text, re.S):
        if len((kept + sentence).rstrip()) > room:
            break
        kept += sentence
    return kept.rstrip() or clip(text, room)


def summary_event(
    built: SiteFiles, plan: MasterPlan, files: list[SiteFile], *, ask_photos: bool = False, add: str = "",
    ready: list[dict] | None = None, first: str = "",
) -> dict:
    """The honest summary: the Builder's words and made_up list, cut to the contract's limits. `add` (the
    details still missing, agent/details.py) ends the text and is never cut off. `ready`: our own follow-ups for what the
    site can't do without, shown first. `first`: asked before anything else is said."""
    made_up = []
    for m in built.made_up:
        what, value = clip(m.what, 60), clip(m.value, 200)
        if what and value and not technical(f"{what} {value}"):
            made_up.append({"what": what, "value": value})
    made_up = made_up[:30]
    ready = ready or []
    no_contact = any(_ABOUT_CONTACT.search(r["label"]) for r in ready)
    summary = plain_words(built.summary)
    if add and summary and not re.search(r"[.!?؟։۔。…:)\]\"'”»]$", summary):  # cut off by a quotation mark of its own: "..., headline"
        whole = re.match(r".*[.!?؟։۔。](?=\s)", summary, re.S)
        summary = whole[0] if whole else "" if no_contact and _ABOUT_CONTACT.search(plan.summary) else plan.summary
    if _FIX_REPORT.search(summary) or no_contact and (dead_ends.asks(summary) or _ABOUT_CONTACT.search(summary)):
        # What a fix round changed, or a booking page that was taken out: not what the site is.
        summary = "" if no_contact and (dead_ends.asks(plan.summary) or _ABOUT_CONTACT.search(plan.summary)) else plan.summary
    room = 399 - len(clip(add, 360)) if add else 400
    text = whole_sentences(summary, room)
    if text.endswith("…") and 0 < len(plan.summary) <= room and not (no_contact and _ABOUT_CONTACT.search(plan.summary)):
        text = plan.summary  # one short sentence that ends beats a long one that doesn't
    if not text:
        pages = [f.path for f in files if f.path.endswith(".html")]
        text = clip(f"{plan.site_name or 'Your site'}: {len(pages)} page{'s' if len(pages) != 1 else ''}.", 400)
        if made_up:
            text = clip(text + " Some details are made up; replace them with real ones.", 400)
    if add:
        if re.search(r"\w$", text):  # "A bakery in Lisbon Visitors can't ..."
            text += "։" if re.search(r"[\u0531-\u0587]$", text) else "."
        add = clip(add, 360)
        text = f"{whole_sentences(text, 399 - len(add))} {add}"
    if first:  # then what is still missing, then as much of the description as fits
        said = text[:len(text) - len(add)].strip() if add else text
        add = whole_sentences(add, 399 - len(first)) if add else ""
        room = 400 - len(first) - len(add) - 2
        said = whole_sentences(said, room) if room > 40 else ""
        text = clip(" ".join(filter(None, [first, "" if said.endswith("…") else said, add])), 400)
    suggestions = []
    for s in built.suggestions:
        label, message = clip(s.label, 40), clip(s.message, 200)
        if no_contact and _ABOUT_CONTACT.search(label):
            continue  # ours asks for the same
        if label and message and not technical(f"{label} {message}"):
            suggestions.append({"label": label, "message": message})
    if made_up and not suggestions:
        kinds = list(dict.fromkeys(m["what"] for m in made_up))[:5]
        suggestions.append(
            {"label": "Add real details", "message": clip("Here are my real details: " + ", ".join(kinds) + ": ", 200)}
        )
    if ask_photos and OWN_PHOTOS["label"] not in {s["label"] for s in suggestions}:
        # Real photos make the biggest difference: ask for them right after the most useful follow-up.
        suggestions.insert(min(1, len(suggestions)), dict(OWN_PHOTOS))
    suggestions = [*ready, *suggestions]
    if first:
        suggestions = [dict(OWN_PHOTOS), *(s for s in suggestions if s["label"] != OWN_PHOTOS["label"])]
    return {"text": text, "made_up": made_up, "suggestions": suggestions[:3]}


# What a shop owner should never read in a message: colour codes, contrast ratios, CSS and file names. These
# come from the fix rounds (the drawn check tells the Builder "#8c3e28 on #fff, contrast 3.9:1 where 4.5:1 is
# needed"), and the Builder's summary repeats them.
# Six hex digits with a digit among them ("#8c3e28") are always a colour code; any other #hex only beside a
# colour word (hashtags such as "#cafe" or "#decade" have no digits); rgb() and hsl() always are.
_HEX6 = r"#(?=[0-9a-f]{0,5}\d)[0-9a-f]{6}(?![\w-])"
_HEX = r"#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?![\w-])"
_COLOUR_WORD = r"(?:colou?rs?|background|رنگ\w*|цвет\w*|գույն\w*)"
_TECHNICAL = re.compile(
    rf"{_HEX6}|{_COLOUR_WORD}[^.!?\n]{{0,40}}{_HEX}|{_HEX}[^.!?\n]{{0,40}}{_COLOUR_WORD}|"
    r"(?<![\d:])(?:\d+[.,٫]\d+|[2-9]|1\d)\s?:\s?1(?![\d:])|\b(?:rgba?|hsla?|var)\(|"
    r"\b[\w-]+\.(?:css|html?|js|json|svg|webp|png|jpe?g|avif|gif|txt|xml)\b|"
    r"\b(?:css|stylesheet|selector|font-size|line-height|z-index|object-fit|aspect-ratio|padding|"
    r"flexbox|media quer(?:y|ies)|aria-[a-z]+|alt text|contrast ratio|wcag|\d+\s?px)\b|:root|<[a-z]+[\s>]",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?؟。։۔])\s+|\n+")


def technical(text: str) -> bool:
    """True if `text` holds a colour code (beside a colour word), a contrast ratio, CSS words or a file name."""
    return bool(_TECHNICAL.search(text or ""))


def plain_words(text: str) -> str:
    """`text` without its technical sentences (see `technical`): what the site has, in the person's words."""
    kept = [s.strip() for s in _SENTENCE_END.split(text or "") if s.strip() and not technical(s)]
    return " ".join(kept)


_RENAME_PATTERNS = [
    re.compile(
        r"^(?:please\s+)?(?:rename|change\s+the\s+(?:site\s+)?(?:name|address))"
        r"(?:\s+(?:it|the\s+site|my\s+site|this\s+site))?\s+to\s+(?P<name>.+?)\s*[.!]?$",
        re.I,
    ),
    re.compile(
        r"^(?:please\s+)?(?:call|name)\s+(?:it|the\s+site|my\s+site|this\s+site)\s+(?P<name>.+?)\s*[.!]?$",
        re.I,
    ),
]


def rename_request(message: str) -> str | None:
    """The new name if the message only asks to rename the site ("call it sweet-lisbon"), else None.

    Deliberately strict: the name must be one slug-like word or quoted, so "call it a blue
    bakery site" is a normal follow-up, not a rename.
    """
    text = message.strip()
    for pattern in _RENAME_PATTERNS:
        m = pattern.match(text)
        if not m:
            continue
        raw = m.group("name").strip()
        quoted = re.fullmatch(r"""["'`“”‘’](.+)["'`“”‘’]""", raw)
        if quoted:
            raw = quoted.group(1)
        elif not re.fullmatch(r"[A-Za-z0-9-]+", raw):
            return None
        return site_name(raw)
    return None


def site_name(text: str) -> str | None:
    """A valid AgenTack site name from free text ("Padaria Sol" -> "padaria-sol"), or None."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    slug = slug[:30].rstrip("-")
    slug = re.sub(r"^[0-9-]+", "", slug)
    return slug if NAME_RE.fullmatch(slug) and "--" not in slug else None


def _vague_fail() -> Issue:
    return Issue(category="other", detail="The reviewer did not approve the site. Re-check it against the request.")


def _role_note(note, heavy: set[str], off: set[str]):
    """What the Builder is told about one picture beyond its role: never in the hero when it is mostly text or
    not about the business, and no section built around one that is not about the business."""
    if note.role.strip().lower() == "logo":
        return note
    role = note.role
    if note.path in heavy:
        role += " with large text: never in the hero (not beside the headline, not as a background)"
    if note.path in off:
        role += ("; not about this business: never in the hero, build no section "
                 "around it, leave it out of the page")
    return replace(note, role=role) if role != note.role else note


@contextmanager
def _timed(stage: str):
    started = time.monotonic()
    try:
        with usage.step(stage):
            yield
    finally:
        log.info("stage=%s elapsed=%.1fs", stage, time.monotonic() - started)
