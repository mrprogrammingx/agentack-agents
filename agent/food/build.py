"""A new site for a food place, from the plan to its files: the model gives the content (agent/food/write.py), code
checks it, finds the pictures and draws the pages. Anything that doesn't fit is built today's way instead."""

import logging
import re

from agent import facts, orders, pages, quality
from agent.design import styles
from agent.food import logo, looks, pictures, shapes, write
from agent.food.content import Contact, FoodContent, Group, Hours, Item, Logo
from agent.food.render import MARK, Site, render, shown_photos
from agent.food.words import supports
from agent.images import ImageNote
from agent.llm import LimitReached, LLMError
from agent.schemas import Issue, MasterPlan, OwnerFact, PagePlan, SiteFile, SiteFiles

log = logging.getLogger(__name__)
_PLACE = re.compile(
    r"\b(?:baker(?:y|ies)|bakehouse|patisserie|pâtisserie|pastry shop|cake shop|caf[eé]s?|caf[eé]teria|coffee ?(?:shop|house|bar|roasters?)|espresso bar|tea ?(?:house|room|shop)|"
    r"restaurants?|bistro|brasserie|gastropub|pizzeria|pizza place|trattoria|osteria|taverna|tavern|steak ?house|grill ?(?:house|room|bar)|wine bar|cocktail bar|tapas bar|sushi bar|juice bar|salad bar|snack bar|"
    r"diner|eatery|brunch (?:place|spot|caf[eé])|canteen|food truck|creperie|crêperie|gelateria|ice cream (?:shop|parlou?r)|sandwich shop|deli|delicatessen|noodle bar|ramen (?:bar|shop)|burger (?:bar|place|joint)|kebab shop|"
    r"bäckerei|konditorei|gasthaus|gaststätte|boulangerie|panader[ií]a|pasteler[ií]a|cafeter[ií]a|restaurantes?|ristorante|panificio|pasticceria|padaria|pastelaria|restoran|lokanta|fırın|pastane|kafe)\b|"
    r"\b(?:пекарн|булочн|кондитерск|кафе\b|кофейн|ресторан|пиццери|столов(?:ая|ой|ую)\b|чайхан|бистро\b|стейк-?хаус|гриль-?бар|винный бар|їдальн|кав['’]ярн)|"
    r"հացատ|հացի փուռ|փուռ|հրուշակեղեն|սրճարան|ռեստորան|ճաշարան|պանդոկ|պիցցերիա|գինու բար|գինետուն|"
    r"نانوایی|قنادی|شیرینی‌?\s?فروشی|رستوران|کافه|کافی‌?\s?شاپ|چایخانه|سفره‌?\s?خانه|پیتزا فروشی|مخبز|مطعم|مقهى|كافيه|حلواني", re.I)
# The word is there, but the business is another one: it serves food places, writes about them or teaches.
_NOT_ONE = re.compile(
    r"\b(?:for|to) (?:\w+ ){0,2}(?:restaurants|caf[eé]s|bakeries|bars|hotels)\b|\b(?:software|app|agency|consult\w*|supplier|wholesale|equipment|furniture|supplies|blog|magazine|directory|"
    r"marketing|interior design|recruit\w*|cooking (?:school|class\w*)|cat[- ]sitting|internet caf[eé])\b|"
    r"\bfür (?:\w+ )?(?:restaurants|cafés|bäckereien)\b|\bpara (?:restaurantes|cafeterías|panaderías)\b|\bpour (?:les )?(?:restaurants|cafés|boulangeries)\b|"
    r"\bдля (?:\w+ )?(?:ресторанов|кофеен|пекарен)\b|ռեստորանների համար|رستوران‌?\s?های|للمطاعم", re.I)


def wanted(plan: MasterPlan, said: str) -> bool:
    """A café, a bakery, a restaurant or the like, in a language whose labels code can write."""
    about = f"{plan.site_name}. {plan.summary}"
    return (plan.style in ("local", "shop", styles.DEFAULT) and supports(plan.language) and bool(_PLACE.search(said) or _PLACE.search(about))
            and not _NOT_ONE.search(said))


def is_food_site(files: list[SiteFile]) -> bool:
    return any(f.path == "base.css" and f.encoding == "utf8" and f.content.startswith(MARK) for f in files)


def design_css(files: list[SiteFile]) -> SiteFile | None:
    return next((f for f in files if f.path == "base.css" and f.encoding == "utf8" and f.content.startswith(MARK)), None)


def without_css(files: list[SiteFile]) -> list[SiteFile]:
    """The files for the Reviewer: the design's own stylesheet, the same on every such site, named but not sent."""
    return [f.model_copy(update={"content": f"{MARK}\n/* the design's own fixed stylesheet: not shown */"}) if is_food_site([f]) else f for f in files]


class NotThisDesign(Exception):
    """The site is built today's way: the reason, for the log."""


class FoodSite:
    """One build. `first()` makes the site; `again(issues)` corrects its content. Both return what the Builder would."""

    def __init__(self, llm, model: str, plan: MasterPlan, request: str, said: str, *, guest: bool, limits, clean,
                 owner: list[OwnerFact], images: list, leave_out: set[str], stock=None, exactly=None, fits=None, agrees=None, eyes=None):
        self.llm, self.model, self.plan, self.request, self.said = llm, model, plan, request, said
        self.guest, self.limits, self.clean, self.owner = guest or pages.one_page(said), limits, clean, owner
        self.stock, self.exactly, self.fits, self.agrees, self.eyes = stock, exactly, fits, agrees, eyes  # eyes: (llm, model) that can look at a picture
        self.logos = [(f, n) for f, n in images if n.role.strip().lower() == "logo"]
        self.mine, self.leave_out = [(f, n) for f, n in images if n.role.strip().lower() != "logo"], leave_out
        self.images: list[tuple[SiteFile, ImageNote]] = list(images)
        self.unshown: set[str] = set()  # the owner's pictures no page shows
        self.draft: write.FoodDraft | None = None
        self.content: FoodContent | None = None

    def first(self) -> SiteFiles:
        draft = self._ask(None)
        if draft.cannot:
            raise NotThisDesign(draft.cannot)
        logos = self._logos(draft)
        content = self._content(draft, logos)
        seen = self._seen(content, draft.headline_food)
        # Twice judged to be about something else (an advert for another company): kept in the files, and the owner is told.
        self.unshown = {f.path for f, _ in self.mine if f.path in self.leave_out and f.path in seen and not seen[f.path].about}
        shown = [(f, n) for f, n in self.mine if f.path not in self.unshown]
        words_in_it = quality.heavy_images([f for f, _ in shown])
        mine = pictures.own(shown, content.name, seen, words_in_it | self.leave_out)
        if any(not p.whole for p in mine):
            content = pictures.place_own(content, shown, mine, seen, draft.headline_food)
        else:
            if self.stock is not None:
                try:
                    content, found = pictures.from_stock(content, draft, self.stock, self.exactly, self.fits, self.limits, self.said, [f for f, _ in self.images], self.agrees)
                    self.images += found
                except LLMError as exc:  # the words are ready and every look works without a photo
                    log.warning("food.no_photos reason=%s", exc.code)
            content = content.model_copy(update={"photos": [*content.photos, *mine]})
        self.draft, self.content = draft, content
        files = self._files()
        there = set(shown_photos(files, self.content))
        log.info("food.owner_pictures sent=%d shown=%d logos=%d", len(self.mine), sum(f.path in there for f, _ in self.mine), len(logos))
        self.unshown |= {f.path for f, _ in self.mine if f.path not in there}
        self.images = [(f, n) for f, n in self.images if f.path in there or any(f.path == g.path for g, _ in [*self.mine, *self.logos])]
        return self._built(files)

    def _logos(self, draft: write.FoodDraft) -> list[Logo]:
        """The logos, ready for the pages; one that can't be read as a picture keeps its file and the name stays as text."""
        out = []
        name = self._name(draft)
        for at, (f, n) in enumerate(self.logos[:3]):
            try:
                new, note, found = logo.prepare(f, n)
                if self.eyes is not None:
                    found = found.model_copy(update={"says_name": logo.read(*self.eyes, new, found, name)})
            except LimitReached:
                new, note, found = f, n, logo.prepare(f, n)[2]
            except (ValueError, OSError, SyntaxError) as exc:
                log.warning("food.logo_unusable error=%s", type(exc).__name__)
                continue
            self.images = [(new, note) if g.path == f.path else (g, m) for g, m in self.images]
            self.logos[at] = (new, note)
            out.append(found)
        return out

    def _seen(self, content: FoodContent, headline_food: str) -> dict[str, pictures.OwnPhoto]:
        if not self.mine or self.eyes is None:
            return {}
        try:
            return pictures.look_at(*self.eyes, self.mine, [i.name for g in content.groups for i in g.items], content.language, headline_food)
        except LimitReached:  # every photo is shown all the same
            return {}

    def pages(self, plan: MasterPlan) -> list[PagePlan]:
        """The pages there are, for the plan."""
        site = Site(self.content, self.guest)
        names = {"index.html": site.w["home"], "menu.html": site.w["menu"], "about.html": site.w["about"], "find-us.html": site.w["visit"]}
        return [PagePlan(path=p, title=names[p], purpose=names[p], sections=[]) for p in site.pages]

    def colours(self) -> list[str]:
        """The design's own, in place of the plan's, which it doesn't use."""
        p = looks.palette(self.content.look, self.content.colour, self.content.tone)
        return [f"background {p['bg']}", f"accent {p['accent']}", f"text {p['ink']}"]

    def typefaces(self) -> str:
        head, body, *_ = looks.fonts(self.content.look, self.content.language)
        return f"{head} for headings, {body} for text"

    def review_note(self) -> str:
        """What the Reviewer must know: which parts are code's, and which files are the owner's own."""
        sent = [f"{f.path} ({'their logo' if n.role.strip().lower() == 'logo' else 'their photo'})" for f, n in [*self.logos, *self.mine]]
        return REVIEW_NOTE + (f" The owner uploaded these files themselves, so they belong on the site: {', '.join(sent)}." if sent else "")

    def labels(self) -> dict[str, str]:
        """The words that are code's own on every page ("Open the map"): no check of the owner's or the model's words is about them."""
        words = Site(self.content, self.guest).w.values()
        return dict.fromkeys([p.path for p in self.pages(self.plan)], "\n".join(w for w in words if isinstance(w, str)))

    def again(self, issues: list[Issue]) -> SiteFiles:
        if issues and all(i.category == "broken" for i in issues):
            return self._simpler(issues)
        try:
            return self._again(issues)
        except (ValueError, NotThisDesign) as exc:  # a correction that can't be drawn: the earlier version stands
            raise LLMError("llm_invalid_output") from exc

    def _simpler(self, issues: list[Issue]) -> SiteFiles:
        """Something doesn't fit as drawn: the same words in a plainer page. No other words would mend it, so none are bought."""
        first = [i for i in issues if re.search(r"\bhero|\bh1\b|first screen", i.detail)]
        c = self.content
        if first:
            c = c.model_copy(update={"hero_photo": "", "headline": c.headline if len(c.headline) <= 24 else ""})
        if len(first) < len(issues):
            c = c.model_copy(update={"groups": [g.model_copy(update={"items": [i.model_copy(update={"photo": ""}) for i in g.items]}) for g in c.groups]})
        self.content = c
        log.info("food.simpler first_screen=%s items=%s", bool(first), len(first) < len(issues))
        return self._built(self._files())

    def _again(self, issues: list[Issue]) -> SiteFiles:
        draft = self._ask(issues).model_copy(update={"summary": self.draft.summary})  # the owner hears what the site has, not what was corrected
        new, was = self._content(draft, self.content.logos), self.content
        photo_of = {i.name: i.photo for g in was.groups for i in g.items}
        groups = [g.model_copy(update={"items": [i.model_copy(update={"photo": photo_of.get(i.name, "")}) for i in g.items]}) for g in new.groups]
        hero = next((p for p in was.photos if p.path == was.hero_photo), None)
        same = hero is not None and (hero.owner or draft.headline_food.casefold() == self.draft.headline_food.casefold() != "")
        self.content = new.model_copy(update={"groups": groups, "photos": was.photos, "hero_photo": was.hero_photo if same else "",
                                              "moment_photo": was.moment_photo, "place_photo": was.place_photo})
        self.draft = draft
        return self._built(self._files())

    # ---- steps -----------------------------------------------------------------------------------------------------

    def _ask(self, issues: list[Issue] | None) -> write.FoodDraft:
        draft = write.ask(self.llm, self.model, self.plan, self.request, self.said, issues, self.draft)
        same = (self.plan.request_language or self.plan.language).split("-")[0] == self.plan.language.split("-")[0]
        draft = write.grounded(draft, self.said, same)
        if headline := orders.asked_headline(self.said):
            keeps = draft.headline_food and draft.headline_food.casefold() in headline.casefold()
            draft = draft.model_copy(update={"headline": headline[:90], **({} if keeps else {"headline_food": "", "headline_photo": ""})})
        return write.checked_words(draft, self.clean)

    def _name(self, d: write.FoodDraft) -> str:
        name = self.plan.site_name.strip() or d.kind or d.headline
        if not name:
            raise NotThisDesign("no_name")
        return name

    def _content(self, d: write.FoodDraft, logos: list[Logo]) -> FoodContent:
        name, look = self._name(d), looks.pick_look(d.look, self.said)
        shape = shapes.pick(f"{d.kind} {name}", self.said, look)
        tone = looks.pick_tone(look, shape, name, self.said, next((x.colour for x in logos if x.colour), ""))
        content = write.content(d, name, self.plan.language, look, shape).model_copy(update={"tone": tone, "logos": logos})
        return self._complete(content)

    def _complete(self, c: FoodContent) -> FoodContent:
        """Every fact of the owner's has its place: what the model left out is put in by code."""
        gone = facts.missing(self.owner, render(c, guest=self.guest))
        talk = self.plan.request_language or self.plan.language
        for fact in gone:
            if (f := facts.for_visitors(fact, self.plan.language, talk, orders.makes_sites(self.said))) is None:
                continue
            label, value = f.label.strip().rstrip("."), f.value.strip()
            if f.kind in ("price", "service") and label:
                groups = [*c.groups] or [Group(items=[Item(name=label[:90], price=value[:30])])]
                if c.groups:
                    last = groups[-1]
                    at = next((n for n, i in enumerate(last.items) if i.name.casefold() == label.casefold()), None)
                    items = [*last.items]
                    if at is None:
                        items.append(Item(name=label[:90], price=value[:30]))
                    else:
                        items[at] = items[at].model_copy(update={"price": value[:30]})
                    groups[-1] = last.model_copy(update={"items": items[:40]})
                c = c.model_copy(update={"groups": groups})
            elif f.kind == "hours" and label and value and len(c.hours) < 7:
                c = c.model_copy(update={"hours": [*c.hours, Hours(days=label[:60], times=value[:60])]})
            elif f.kind == "address" and not c.address:
                c = c.model_copy(update={"address": (value or label)[:160]})
            elif f.kind == "contact" and len(c.contacts) < 6 and (kind := _contact_kind(f"{label} {value}")):
                c = c.model_copy(update={"contacts": [*c.contacts, Contact(kind=kind, value=(value or label)[:120])]})
            elif label and len(f"{label} {value}") <= 60 and len(c.features) < 8:
                c = c.model_copy(update={"features": [*c.features, f"{label} {value}".strip()]})
            elif label and len(c.about) < 4:
                c = c.model_copy(update={"about": [*c.about, f"{label} {value}".strip()[:399] + "."]})
        if gone:
            log.info("food.completed facts=%d kinds=%s", len(gone), ",".join(sorted(f.kind for f in gone)))
        return c

    def _files(self) -> list[SiteFile]:
        return render(self.content, guest=self.guest)

    def _built(self, files: list[SiteFile]) -> SiteFiles:
        log.info("food.built look=%s pages=%d photos=%d", self.content.look, sum(f.path.endswith(".html") for f in files), len(self.content.photos))
        return SiteFiles(files=files, summary=self.draft.summary)


def _contact_kind(text: str) -> str:
    low = text.casefold()
    for kind in ("whatsapp", "instagram", "telegram"):
        if kind in low:
            return kind
    if "@" in text and re.search(r"@[^\s@]+\.\w{2,}", text):
        return "email"
    return "phone" if len(re.sub(r"\D", "", text)) >= 7 else ""


# For the Reviewer: what in these pages is code's, so it judges the words, the facts and the safety.
REVIEW_NOTE = ("Code drew these pages in a design made by hand; the model wrote only their words. Judge every word: facts, language, claims, "
               "safety, and whether everything the owner gave is there. A drawn shape instead of a photo, one page for a small place, and a "
               "missing section for what the owner didn't give are right. The design has its own colours and fonts: the plan's don't apply to it. Don't ask for another layout, style, section, photo or animation.")

# For the Builder when it changes such a site later.
CHANGE_NOTE = """## This site has a design of its own
Its base.css is not the design system your instructions describe: ignore what they say about base.css, its classes and the
page structure. Never change, replace or unlink base.css, and keep every class, id and attribute of the pages.
- Colours and fonts are the variables in styles.css. To change a colour, change --accent there, with --on-accent (text on it, 4.5:1)
  and --accent-ink (the accent as small text on the page, 4.5:1); --bg, --surface, --tint, --ink and --muted for the page itself.
- An item without a photo: `<li class="row"><div class="row__line"><h3>Name</h3><span class="dots" aria-hidden="true"></span><bdi class="price">$4</bdi></div><p>Text</p></li>`
  in a `<ul class="rows">`. Copy a neighbouring item and change its words. The same item can stand on index.html and menu.html: change both.
- A new section: `<section class="section place place--words" id="..."><div class="wrap place__grid"><div class="place__words"><h2 style="--long:8">Title</h2><p>Text</p></div></div></section>`
  inside <main>, before the section with id="visit". Short facts: `<ul class="features"><li>Fact</li></ul>`. Extra rules go at the end of styles.css.
- Hours, address and contacts stand in the first screen, the visit section and the footer of every page: change each of them."""
