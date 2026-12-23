"""Orchestrator: Planner -> Builder -> checks -> Reviewer -> (fix rounds) -> publish.

Yields the public events of docs/API.md (questions, planning, plan, building, file, preview,
checking, checks, reviewing, review, fixing, summary, published, renamed, refused, failed).
A `preview` without "url" carries the round's files: the service stores them as the chat's draft
and fills in the URL. Agents never publish; the URL comes only from AgenTack's response.
"""

import base64
import contextvars
import logging
import queue
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from agent import autofix, checks, claims_fix, details, i18n, pages, quality, render, reword, structure, usage
from agent import stock as stock_photos
from agent.questions import about_the_questions, kinds_skipped, with_kinds_question
from agent.agents import builder, planner, reviewer
from agent.design import styles
from agent.events import clip, clip_list
from agent.llm import FallbackLLM, LLMClient, LLMError
from agent.screenshots import Screened
from agent.stock import photo_checker, picture_checker
from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import Issue, MadeUp, MasterPlan, Review, SiteFile, SiteFiles

log = logging.getLogger(__name__)

MAX_FIX_ROUNDS = 2
# AgenTack's site-name rule: 3-30 chars, lowercase letters, digits and hyphens, starts with a letter.
NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")
# Refusals of the *name* (taken, reserved, blocked, not allowed for this key): publish again without it.
_NAME_REFUSED_STATUSES = (403, 409, 422)
# 422s the Builder cannot fix by changing files.
_UNFIXABLE_422 = {"site_limit_reached", "name_unavailable", "name_not_allowed"}
_MAX_EVENT_PATH = 200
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
    still drawn broken after the last fix round ends with failed("broken_layout"), its problems listed.
    `on_usage(build id, kind, outcome, {model: token counts})` gets the run's tokens when it ends; the
    outcome is the last event's type, or "error" for a run that didn't get to one. With `changes_only`, a
    Builder call that has current files (a follow-up, a fix round) asks for its changes only (agent/patch.py);
    with `fix_changes_only`, only a fix round does.
    `screen` (agent/screenshots.py, when on) checks this request's uploads before any other model sees them and
    returns the pictures to use; they join `images`. `left_out_pictures` (left out, over the limit, not checked) carries an
    earlier run's counts over a round of questions.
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
                    fix_changes_only, screen, left_out_pictures,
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
        yield Event("failed", {"code": exc.code, "status": exc.status})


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
    fix_changes_only=False, screen=None, left_out_pictures=(0, 0, 0),
) -> Iterator[Event]:
    follow_up = site_id is not None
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
            plan = planner.revise(llms.planner, models.planner, request, draft_plan, answers)
        elif ask and not follow_up:
            plan, questions = planner.plan_or_ask(llms.planner, models.planner, request)
            if not plan.refusal.strip() and styles.choose(plan.style, request, None) == "shop" \
                    and not kinds_named(plan, request):
                # A shop whose request names no goods asks what it sells in these first questions, whatever the
                # Planner asked: there is never a second round (the platform can't answer one).
                language = i18n.resolve_language(request, plan.request_language, plan.language)
                questions = with_kinds_question(questions, language, plan.interface_texts)
            if questions and not plan.refusal.strip():
                yield Event("questions", {"questions": questions}, internal={
                    "plan": plan, "images": images, "left_out_pictures": [left_out_count, over_limit, unchecked],
                })
                return
        else:
            plan = planner.plan(llms.planner, models.planner, request, current_files, style=current_style)
    if plan.refusal.strip():
        yield Event("refused", {"reason": clip(plan.refusal, 300)})
        return
    # Code has the last word on the style: an unknown one gets the default, and a follow-up keeps the site's
    # own unless the person asked for another look.
    plan = plan.model_copy(update={"style": styles.choose(plan.style, request, current_style)})
    restyle = follow_up and plan.style != current_style
    said: str | None = None  # a new site's request and every answer: a shop's tiles name their kinds from these
    if not follow_up:
        said = "\n".join([request, *(a["answer"] for a in _answers(answers))])
        plan = structure.scrub_plan(plan, said)
        plan = claims_fix.soften_plan(plan, said)  # never tell the Builder to write what the checks refuse
        plan = planner.without_brand_name(plan, said)  # never "Telegram Trading", nor "Openss" from @openss
        if plan.style == "shop":
            skipped = kinds_skipped(_answers(answers))
            plan = pages.plan_shop_pages(plan, said, catalogue_of(plan, said, skipped))
            plan = plan.model_copy(update={"photo_queries": shop_queries(plan, said, skipped)})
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
    if stock is not None and not follow_up and not own_photos and plan.photo_queries:
        with _timed("stock"):
            # A shop's searches are the store and then one per kind of thing sold: those kinds are what a photo
            # may show, so a clothes rack on a grocery's site is turned down (in code by its tags, then by the model).
            shop = plan.style == "shop"
            kinds = plan.photo_queries[:stock_photos.MAX_STOCK] if shop else []
            fits = photo_checker(llms.reviewer, models.reviewer, plan.summary or plan.site_name, categories=kinds,
                                 language=plan.language)
            queries = plan.photo_queries[:stock_photos.MAX_STOCK if shop else 3]
            roles: list[str] = []
            if shop and len(queries) < stock_photos.MAX_STOCK and any(_ABOUT_PAGE.search(p.path) for p in plan.pages):
                # One more search for the About page's first section, within the limit: the store's search again
                # (a photo already taken is skipped, so it finds the next one).
                roles = [""] * len(queries) + ["stock photo for the About page's first section"]
                queries = [*queries, queries[0]]
            images = [*images, *stock.photos(queries, limits, [f for f, _ in images], fits=fits, categories=kinds,
                                             summary=plan.summary, roles=roles, shop=shop)]

    # Binary files ride along unchanged: the site's current ones, replaced or joined by new images.
    image_files = [f for f, _ in images]
    notes = [n for _, n in images]
    new_paths = {f.path for f in image_files}
    carry = [f for f in current_files or [] if f.encoding == "base64" and f.path not in new_paths] + image_files
    # The starter design system: every new site gets it; an existing site keeps it up to date if it has it.
    if not follow_up or any(f.path == autofix.BASE_CSS for f in current_files or []):
        carry = [f for f in carry if f.path != autofix.BASE_CSS] + [base_css(plan.style)]
    carry_paths = {f.path for f in carry}
    # Our own sites (with base.css) are drawn in a browser before publishing; the person's own uploaded
    # sites are theirs, so only the static checks look at those.
    ours = any(f.path == autofix.BASE_CSS for f in carry)
    before = {f.path: f.content for f in current_files or [] if f.encoding == "utf8"}
    heavy = quality.heavy_images(carry)
    notes = [_role_note(n, heavy, off) for n in notes]

    def drawn_issues(attempt: "_Attempt") -> list[Issue]:
        """The drawn-page check for the pages this build changed (all of them on a new site)."""
        attempt.drawn = True
        if draw is None or not ours:
            return []
        changed = [
            f.path for f in attempt.files
            if f.encoding == "utf8" and checks.extension(f.path) == "html" and before.get(f.path) != f.content
        ]
        if not changed:
            return []
        with _timed("drawing"):
            result = draw(attempt.files, changed)
        if isinstance(result, render.Drawn):  # render.check_and_fix_pages: colours fixed in code
            attempt.files = result.files
            if result.fixed:
                log.info("pipeline.contrast_fix round=%d fixes=fixed the colour of %d texts", attempt.round, result.fixed)
            return result.issues
        return result

    # Only the person's own uploads may be a logo; only https addresses they gave may load as pictures.
    logos = quality.logo_paths(notes) | {
        f.path for f in current_files or [] if f.encoding == "base64" and quality.is_logo_path(f.path)
    }
    uploaded = {f.path for f in carry}
    allowed_urls = frozenset(re.findall(r"https://[^\s\"'<>)]+", request))
    # What the person wrote, answers included: the facts a new site may state (numbers, addresses).
    given = "\n".join([request, *(a["answer"] for a in _answers(answers) if a.get("own"))])
    # WhatsApp's green: only if asked for, now or (a follow-up) before, when the site already has it.
    green = autofix.asks_whatsapp_green(given) or any(
        "button--whatsapp-green" in html for path, html in before.items() if checks.extension(path) == "html"
    )
    shown = [f for f in current_files or [] if f.path not in new_paths] + image_files if current_files else None

    def do_review(attempt: _Attempt) -> Review:
        with _timed("reviewing"):
            return reviewer.review(
                llms.reviewer, models.reviewer, request, plan, attempt.files, follow_up,
                made_up=attempt.built.made_up, images=notes, restyle=restyle, doubts=attempt.doubts,
            )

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

    attempts: list[_Attempt] = []
    issues: list[Issue] = []
    # The language the person writes in: the checks and the review reach them as a plain line in it.
    talk_language = i18n.resolve_language(request, plan.request_language, plan.language)
    base = shown
    rounds = 0
    repaired: _Attempt | None = None  # the attempt a fix round starts from
    while True:
        if rounds == 0:
            yield Event("building")
        else:
            yield Event("fixing", {"n_issues": len(issues), "round": rounds})
        with _timed("building"):
            built = yield from _build_streaming(
                lambda on_file: builder.build(
                    llms.builder, models.builder, plan, request, issues, base,
                    limits=limits, images=notes, made_up=made_up, on_file=on_file, base_css=ours, restyle=restyle,
                    changes_only=changes_only or (fix_changes_only and rounds > 0),
                    previous=repaired.built if repaired else None,
                ),
                rounds,
            )
        files = [f for f in built.files if f.path not in carry_paths and f.encoding == "utf8"] + carry
        files, fixed = autofix.autofix(
            files, site_name=plan.site_name, logos=logos, uploaded=uploaded, language=plan.language,
            allow_svg="svg" in limits.extensions, allow_scripts=not limits.trial_rules, whatsapp_green=green,
            heavy=heavy, given=given, off=off, said=said,
        )
        if fixed:
            log.info("pipeline.autofix round=%d fixes=%s", rounds, ";".join(fixed))
        yield Event("preview", {"round": rounds}, files=files)

        yield Event("checking")
        # As the Builder wrote them: a fix in code must never hide that a file stops part-way.
        found = checks.incomplete([f for f in built.files if f.path not in carry_paths])
        found += checks.check_site(files, limits, allowed_urls)
        found += quality.text_heroes(files, heavy | off)
        found += [
            i for i in quality.check_quality(
                files, logos=logos, uploaded=uploaded, request=None if follow_up else given, before=before,
                not_hero=heavy | off,
            ) if i not in found
        ]
        doubts: list[str] = []
        lessons: list[Issue] = []
        if ours:
            claims = quality.unprovided_claims(files, given, before)
            if claims:  # a sentence or two: reworded by the small model, not by rewriting the site
                with _timed("rewording"):
                    files, n = reword.reword(llms.reviewer, models.reviewer, files, given, before)
                log.info("pipeline.reworded round=%d texts=%d", rounds, n)
                claims = quality.unprovided_claims(files, given, before) if n else claims
            found += claims
            found += [i for i in structure.footer_pages_problems(files) if i not in found]
            style = styles.of_site(files)
            if style:
                found += [i for i in structure.contact_problems(files) if i not in found]
                found += [i for i in structure.order_band_problems(files, style) if i not in found]
                found += [i for i in structure.section_visual_problems(files, style) if i not in found]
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
            attempt.review = do_review(attempt)
            if safety_refused(attempt):
                yield Event("refused", {"reason": i18n.text("refused", i18n.resolve_language(request, plan.request_language, plan.language), plan.interface_texts)})
                return
            yield Event("review", _review_event(attempt, talk_language))

        if attempt.ok:
            chosen = attempt
        elif rounds < MAX_FIX_ROUNDS:
            issues = attempt.check_issues or attempt.review.issues or [_vague_fail()]
            if not (changes_only or fix_changes_only):  # lessons are for a whole rewrite: code already put them right
                issues = [*issues, *(i for i in attempt.lessons if i not in issues)]
            base, rounds, repaired = attempt.files, rounds + 1, attempt  # with the colours the drawn check fixed
            continue
        else:
            log.info("pipeline.cap_reached attempts=%d", len(attempts))
            chosen = None
            for candidate in sorted(
                (a for a in attempts if not a.rejected), key=lambda a: (*a.score(), -attempts.index(a))
            ):
                if not candidate.drawn:
                    candidate.check_issues = candidate.check_issues + [
                        i for i in drawn_issues(candidate) if i not in candidate.check_issues
                    ]
                if not candidate.broken:
                    chosen = candidate
                    break
            if chosen is None:
                # Never publish a site that would be drawn broken (icons covering the screen, no styles).
                log.warning("pipeline.broken_layout attempts=%d", len(attempts))
                best = min((a for a in attempts if not a.rejected), key=lambda a: (*a.score(), -attempts.index(a)))
                left = [i for i in best.check_issues if i.category == quality.BROKEN]
                yield Event("failed", {"code": "broken_layout", "problems": clip_list(map(_issue_text, left), 160, 5)})
                return
            if chosen.review is None:
                # Never publish anything the Reviewer has not seen (safety gate).
                yield Event("reviewing")
                chosen.review = do_review(chosen)
                if safety_refused(chosen):
                    yield Event("refused", {"reason": i18n.text("refused", i18n.resolve_language(request, plan.request_language, plan.language), plan.interface_texts)})
                    return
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
        try:
            with _timed("publishing"):
                if follow_up:
                    result = agentack.replace_site(site_id, chosen.files)
                elif name:
                    try:
                        result = agentack.create_site(chosen.files, name=name)
                    except AgenTackError as exc:
                        if exc.status not in _NAME_REFUSED_STATUSES or exc.code == "site_limit_reached":
                            raise
                        # Maybe the name, maybe the files: try once without the name, then never again.
                        log.info("pipeline.name_refused code=%s", exc.code)
                        name = None
                        result = agentack.create_site(chosen.files)
                else:
                    result = agentack.create_site(chosen.files)
        except AgenTackError as exc:
            if exc.status == 422 and exc.code not in _UNFIXABLE_422 and rounds < MAX_FIX_ROUNDS:
                log.warning("pipeline.publish_rejected code=%s", exc.code)
                chosen.rejected = True
                issues = [Issue(category="agentack", detail=f"Upload rejected ({exc.code}): {exc.message}")]
                base, rounds, repaired = chosen.files, rounds + 1, chosen
                continue
            raise

        # The closing message is in the person's language, which may differ from the site's.
        talk = plan.request_language or plan.language
        add = details.line(details.missing(plan.useful_details, chosen.files, given, products=no_products), talk) if ours else ""
        if left_out:
            add = " ".join(filter(None, [structure.ask_for_work(talk), add]))
        unshown = sum(1 for f in chosen.files if f.path in off)  # never dropped: kept in the files, named here
        add = " ".join(filter(None, [details.picture_line(unshown, talk), add]))
        add = " ".join(filter(None, [details.left_out_line(left_out_count, over_limit, talk, unchecked), add]))
        built = chosen.built
        if removed_pages:
            titles = [p.title for p in plan.pages if p.path in removed_pages]
            built = built.model_copy(update={"summary": pages.without_pages(built.summary, titles)})
        yield Event("summary", summary_event(
            built, plan, chosen.files, ask_photos=not follow_up and not own_photos, add=add,
        ))
        yield Event("preview", {"url": result.url, "round": chosen.round})
        yield Event(
            "published",
            {"url": result.url, "site_id": result.site_id, "version": result.version},
            files=chosen.files,
        )
        return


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


_ABOUT_PAGE = re.compile(r"(?:^|/)about(?:[-_]us)?\.html?$", re.IGNORECASE)


def _answers(answers: list[dict] | None) -> list[dict]:
    """The answers that are answers: words about the questions themselves ("ask in English") are no fact."""
    return [a for a in answers or [] if not (a.get("own") and about_the_questions(a["answer"]))]


def base_css(style: str = "") -> SiteFile:
    """The base.css of a site in `style` (agent/design/styles); "" is the core alone."""
    return SiteFile(path=autofix.BASE_CSS, content=styles.css(style), encoding="utf8")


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


def summary_event(
    built: SiteFiles, plan: MasterPlan, files: list[SiteFile], *, ask_photos: bool = False, add: str = "",
) -> dict:
    """The honest summary: the Builder's words and made_up list, cut to the contract's limits. `add` (the
    details still missing, agent/details.py) ends the text and is never cut off."""
    made_up = []
    for m in built.made_up:
        what, value = clip(m.what, 60), clip(m.value, 200)
        if what and value and not technical(f"{what} {value}"):
            made_up.append({"what": what, "value": value})
    made_up = made_up[:30]
    text = clip(plain_words(built.summary), 400)
    if not text:
        pages = [f.path for f in files if f.path.endswith(".html")]
        text = clip(f"{plan.site_name or 'Your site'}: {len(pages)} page{'s' if len(pages) != 1 else ''}.", 400)
        if made_up:
            text = clip(text + " Some details are made up; replace them with real ones.", 400)
    if add:
        add = clip(add, 360)
        text = f"{clip(text, 399 - len(add))} {add}"
    suggestions = []
    for s in built.suggestions:
        label, message = clip(s.label, 40), clip(s.message, 200)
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
