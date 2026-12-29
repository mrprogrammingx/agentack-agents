"""Design styles: one shared core (base.css) and a layer per style (agent/design/styles), picked by the
Planner, checked in code, kept on follow-ups unless the person asks for another look."""

import pytest

from agent.agents import builder
from agent.design import styles
from agent.pipeline import Models, base_css, run_pipeline
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, review, site


class Recorder(FakeLLM):
    """FakeLLM that keeps each call's system prompt too."""

    systems: list[tuple[str, str]]

    def __init__(self, script):
        super().__init__(script)
        self.systems = []

    def chat(self, model, system, messages, schema, on_text=None):
        self.systems.append((schema.__name__, system))
        return super().chat(model, system, messages, schema, on_text)


def build(request="a bakery", *, style="", current=None, site_id=None, agentack=None):
    llm = Recorder([(MasterPlan, plan(style=style)), (SiteFiles, site()), (Review, review())])
    agentack = agentack or FakeAgenTack()
    if site_id:
        agentack.sites[site_id] = {"files": [], "version": 1, "slug": site_id}
    events = list(run_pipeline(request, llm=llm, agentack=agentack.client(), models=Models("p", "b", "r"),
                               site_id=site_id, current_files=current))
    published = next(e for e in events if e.type == "published")
    return next(f.content for f in published.files if f.path == "base.css"), llm


def old_site(style: str = "") -> list[SiteFile]:
    return [*(SiteFile(**f) for f in site()["files"]), base_css(style)]


def mark(css: str) -> str:
    return styles.of_site([SiteFile(path="base.css", content=css)])


SHOP_CAP = 23000  # 12500 before the redesign, 17750 before the shared polish; the layer is 21250 characters

# ---- composing ---------------------------------------------------------------------------------------

def test_the_core_alone_is_base_css_and_every_style_adds_a_small_layer_after_it():
    core = styles.css("")
    assert core.startswith("/* AgenTack starter design system") and mark(core) == ""
    for name in styles.STYLES:
        css = styles.css(name)
        assert mark(css) == name and core in css
        # The shop layer was redesigned (image-led: photo hero, bento grid, step cards): its cap is its own.
        assert len(css) - len(core) < (SHOP_CAP if name == "shop" else 12500)
    assert styles.css("brutalist") == core


def test_the_layers_and_prompts_load_nothing_and_name_no_side():
    """Logical sides only, so one rule serves both directions; no network."""
    import re

    for name in styles.STYLES:
        layer = styles.css(name)[len(styles.css("")):]
        assert "url(" not in layer and "@import" not in layer
        assert not re.search(r"(?<![\w-])(left|right|margin-left|margin-right|padding-left|padding-right)\s*:", layer)
        assert "text-align: left" not in layer and "text-align: right" not in layer


# ---- choosing ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("planned, got", [
    ("shop", "shop"), ("Local", "local"), ("portfolio", "portfolio"), ("", "clinic"), ("brutalist", "clinic")])
def test_a_new_site_gets_the_planners_style_or_the_default(planned, got):
    css, llm = build(style=planned)
    assert mark(css) == got
    systems = dict(llm.systems)
    assert f"## Design style: {got}" in systems["SiteFiles"]
    assert systems["SiteFiles"].startswith(builder.PROMPT)
    assert f"## Design style: {got}" in llm.calls[-1].prompt  # the Reviewer is told


# The Planner answers "shop" for a clinic site each time: only the person's own words let that through.
KEEP = [
    "make it nicer", "change the colour", "change the colours to blue", "make it look nicer",
    "make the design nicer", "change the colour of the design", "don't change the design", "add a new section about prices",
    "change the text, keep the same style", "change the colours, not the layout",
    "قشنگ‌ترش کن", "رنگش رو عوض کن", "رنگ طراحی رو تغییر بده", "طرح را عوض نکن", "یک بخش جدید اضافه کن",
    "غير اللون", "اجعله أجمل", "измени цвет", "сделай красивее", "փոխիր գույնը", "cambia el color",
    "ändere die Farbe", "rengi değiştir", "tasarımı değiştirme",
]
CHANGE = [
    "change the design", "give it a different look", "I want another layout", "redesign it", "try a new style, please",
    "طرح سایت رو عوض کن", "یه استایل دیگه می‌خوام", "ظاهرش رو تغییر بده", "یک قالب متفاوت",
    "غيّر التصميم", "أريد تصميم مختلف", "измени дизайн", "хочу другой стиль", "փոխիր դիզայնը",
    "cambia el diseño", "change le design", "ändere das Design", "tasarımı değiştir",
]


@pytest.mark.parametrize("request_", KEEP)
def test_a_follow_up_that_asks_for_no_new_look_keeps_the_style(request_):
    assert styles.choose("shop", request_, "clinic") == "clinic"
    assert styles.choose("shop", request_, "") == ""


@pytest.mark.parametrize("request_", CHANGE)
def test_a_follow_up_that_asks_for_a_new_look_gets_it(request_):
    assert styles.choose("shop", request_, "clinic") == "shop"
    assert styles.choose("shop", request_, "") == "shop"
    assert styles.choose("", request_, "clinic") == "clinic"  # nothing to change to


@pytest.mark.parametrize("request_", ["make it nicer", "change the colour"])
def test_make_it_nicer_and_change_the_colour_keep_the_published_style(request_):
    css, llm = build(request_, style="shop", current=old_site("local"), site_id="site_9")
    assert css == styles.css("local")
    assert "New design style" not in next(c.prompt for c in llm.calls if c.schema == "SiteFiles")
    assert "## Existing site: design style\nlocal" in llm.calls[0].prompt


def test_asking_for_another_look_changes_it_and_tells_the_builder_and_reviewer():
    css, llm = build("give it a different look", style="portfolio", current=old_site("local"), site_id="site_9")
    assert css == styles.css("portfolio", 3)
    assert "## New design style" in next(c.prompt for c in llm.calls if c.schema == "SiteFiles")
    assert "asked for this new look" in llm.calls[-1].prompt


def test_a_site_from_before_styles_keeps_exactly_its_look():
    css, llm = build("add our opening hours", style="clinic", current=old_site(), site_id="site_9")
    assert css == styles.css("")
    assert "## Design style" not in dict(llm.systems)["SiteFiles"] + llm.calls[-1].prompt


def test_a_site_from_before_styles_can_be_given_one():
    css, _ = build("redesign it", style="shop", current=old_site(), site_id="site_9")
    assert css == styles.css("shop", 3)


def test_the_persons_own_site_gets_no_base_css_and_no_style():
    own = [SiteFile(**f) for f in site()["files"]]
    llm = Recorder([(MasterPlan, plan(style="shop")), (SiteFiles, site()), (Review, review())])
    agentack = FakeAgenTack()
    agentack.sites["site_9"] = {"files": [], "version": 1, "slug": "s"}
    events = list(run_pipeline("redesign it", llm=llm, agentack=agentack.client(), models=Models("p", "b", "r"),
                               site_id="site_9", current_files=own))
    assert all(f.path != "base.css" for e in events if e.type == "published" for f in e.files)
    assert dict(llm.systems)["SiteFiles"] == builder.PROMPT
