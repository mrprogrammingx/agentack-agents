"""Several pages for a signed-in business that sells items, one for a guest; times and prices never break."""

import pytest

from agent import look, pages
from agent.pipeline import Models, run_pipeline
from agent.schemas import MasterPlan, OwnerFact, PagePlan, Review, SiteFiles
from tests.fakes import FakeAgenTack, FakeLLM, plan, site

ITEMS = "Sourdough 6 euro, croissant 3 euro, cinnamon roll 4 euro, baguette 2 euro."
VISIT = " Open Monday to Friday 7:00-18:00. 14 Old Mill Street."
ABOUT = " We bake with our own starter, we mill some flour ourselves and dogs are welcome."


def facts(*kinds):
    return [OwnerFact(kind=k, said=f"{k} {i}", label=f"{k} {i}") for i, k in enumerate(kinds)]


def planned(*kinds, sells=True, **more):
    home = PagePlan(path="index.html", title="Bakery", purpose="Home", sections=["Hero"])
    extra = PagePlan(path="gallery.html", title="Gallery", purpose="Photos", sections=["Photos of bread"])
    return MasterPlan.model_validate({**plan(), "style": "local", "language": "en", "sells_items": sells, "pages": [home, extra],
                                      "owner_facts": facts(*kinds), **more})


def paths(p):
    return [x.path for x in p.pages]


FOUR = ("price",) * 4


def test_a_signed_in_seller_gets_a_page_for_each_thing_that_has_content():
    assert paths(pages.plan_site_pages(planned(*FOUR, "hours", "address"), ITEMS + VISIT, guest=False)) == ["index.html", "products.html", "find-us.html"]
    full = pages.plan_site_pages(planned(*FOUR, "hours", "address", "feature", "feature", "feature"), ITEMS + VISIT + ABOUT, guest=False)
    assert paths(full) == ["index.html", "products.html", "about.html", "find-us.html"]
    assert [p.title for p in full.pages][1:] == ["Products", "About", "Find us"]
    assert paths(pages.plan_site_pages(planned(*FOUR), ITEMS, guest=False)) == ["index.html", "products.html"]


@pytest.mark.parametrize("p, said, guest", [
    (planned("price", "price", "hours", "address"), "Bread 6 euro, rolls 4 euro." + VISIT, False),  # few facts: one strong page
    (planned(*FOUR, "hours", "address"), ITEMS + VISIT, True),
    (planned(*FOUR, "hours", "address"), "A one-page site. " + ITEMS + VISIT, False),
])
def test_one_page_keeps_every_planned_section(p, said, guest):
    one = pages.plan_site_pages(p, said, guest=guest)
    assert paths(one) == ["index.html"] and one.pages[0].sections == ["Hero", "Photos of bread"]


def test_services_and_other_sites_keep_the_planners_pages():
    salon = planned(*FOUR, sells=False)
    assert pages.plan_site_pages(salon, ITEMS, guest=False) == salon


def test_the_pipeline_tells_guests_apart():
    from agent.checks import limits_from

    trial = limits_from({"kind": "trial", "uploads": {"max_files": 20, "max_file_bytes": 10**6, "max_site_bytes": 10**7, "file_types": ["html", "css"]}})
    for limits, want in ((limits_from({"kind": "standard"}), 3), (trial, 1)):
        llm = FakeLLM([(MasterPlan, planned(*FOUR, "hours", "address").model_dump()), (SiteFiles, site()), (Review, Review(passed=True, issues=[]).model_dump())])
        events = run_pipeline("A website for a bakery. " + ITEMS + VISIT, llm=llm, agentack=FakeAgenTack().client(),
                              models=Models("p", "b", "r"), limits=limits)
        shown = next(e.data["pages"] for e in events if e.type == "plan")  # the build itself is not the point here
        assert len(shown) == want, shown


def test_times_and_prices_stay_on_one_line():
    html = ('<html><head><title>Open 7:00–18:00</title></head><body><main><p>Open 7:00–18:00 and 8:00 - 15:00.</p><dl><dd>7:00 am – 4:00 pm</dd></dl>'
            '<p>from €70, $3.50, 3500 դրամ</p><a href="tel:7:00–18:00">x</a><script>var a="7:00–18:00"</script></main></body></html>')
    out = look.unbroken(html)
    for whole in ("7:00–18:00</span>", "8:00 - 15:00</span>", "7:00 am – 4:00 pm</span>", "from €70</span>", "$3.50</span>", "3500 դրամ</span>"):
        assert f'<span class="nowrap">{whole}' in out, whole
    assert "<title>Open 7:00–18:00</title>" in out and 'href="tel:7:00–18:00"' in out and 'var a="7:00–18:00"' in out
    assert look.unbroken(out) == out


def test_find_us_stays_on_a_site_with_an_address_and_no_phone():
    """A live test build paid two fix rounds for a page code had itself deleted."""
    wanted = planned(*FOUR, "hours", "address")
    llm = FakeLLM([(MasterPlan, wanted.model_dump()), (SiteFiles, four_pages()), (Review, Review(passed=True, issues=[]).model_dump())] + [(SiteFiles, four_pages()), (Review, Review(passed=True, issues=[]).model_dump())] * 2)
    events = list(run_pipeline("A website for a bakery. " + ITEMS + VISIT, llm=llm, agentack=FakeAgenTack().client(), models=Models("p", "b", "r")))
    assert len([f for f in events[-1].files if f.path.endswith(".html")]) == 3, [f.path for f in events[-1].files]


def four_pages():
    third = pages.plan_site_pages(planned(*FOUR, "hours", "address"), ITEMS + VISIT, guest=False).pages[-1].path  # as code names it
    made = site()
    index = made["files"][0]["content"]
    nav = '<nav><ul><li><a href="index.html">Home</a></li><li><a href="products.html">Products</a></li><li><a href="THIRD">Find us</a></li></ul></nav>'
    page = lambda h: index.split("<body")[0] + f'<body>{nav.replace("THIRD", third)}<main><section><h1>{h}</h1><p>Sourdough 6 euro. 14 Old Mill Street.</p></section></main></body></html>'  # noqa: E731
    made["files"] = [f for f in made["files"] if not f["path"].endswith(".html")] + [
        {**made["files"][0], "path": p, "content": page(h)} for p, h in (("index.html", "Bread"), ("products.html", "Products"), (third, "Find us"))]
    return made


def menu(*names):
    rows = "".join(f'<li><div class="menu__line"><span class="menu__name">{n}</span><span class="menu__price">$1</span></div></li>' for n in names)
    return f'<ul class="menu">{rows}</ul>'


def test_the_home_page_names_a_few_items_and_the_products_page_lists_them():
    from agent.schemas import SiteFile

    home = f'<main><section><h2>What we bake</h2><div class="menu-show"><img src="a.png" alt=""><div><div class="section__head"><h2>What we bake</h2></div>{menu(*"ABCDEF")}</div></div></section></main>'
    files = [SiteFile(path="index.html", content=home), SiteFile(path="products.html", content=f"<main>{menu(*'ABCDEF')}</main>")]
    out = pages.short_list(files)
    assert out[0].content.count("<li>") == 4 and out[0].content.count("What we bake") == 1 and out[1] == files[1]
    assert pages.short_list(out) == out
    assert pages.short_list(files[:1]) == files[:1]  # no other page: the list is the site's only one
    other = [files[0], SiteFile(path="products.html", content=f"<main>{menu(*'ABC')}</main>")]
    assert pages.short_list(other) == other  # an item would be lost


def test_the_home_page_leaves_hours_to_find_us_and_links_the_menu_once():
    from agent.schemas import SiteFile

    hero = '<section class="hero"><h1>Bread</h1><dl class="fact-row"><div><dt>Address</dt><dd>14 Old Mill Street</dd></div></dl></section>'
    intro = '<section><p>A short list. <a href="products.html">See all items.</a></p><a class="button" href="products.html">Full menu</a></section>'
    facts_ = '<section><h2>Open</h2><dl class="fact-row"><div><dt>Weekdays</dt><dd><span class="nowrap">7:00–18:00</span></dd></div></dl></section>'
    files = [SiteFile(path="index.html", content=f"<main>{hero}{intro}{facts_}</main>"), SiteFile(path="products.html", content="<main></main>"),
             SiteFile(path="find-us.html", content="<main><p>7:00–18:00, 14 Old Mill Street</p></main>")]
    out = pages.lean_home(files)[0].content
    assert hero in out and "Open" not in out and "A short list" not in out and "Full menu" in out
    assert pages.lean_home(files[:2])[0].content.count("Open") == 1  # no Find us page: the hours stay
    elsewhere = [*files[:2], SiteFile(path="find-us.html", content="<main><p>14 Old Mill Street</p></main>")]
    assert "7:00–18:00" in pages.lean_home(elsewhere)[0].content  # said nowhere else: it stays


def test_a_stall_with_few_facts_is_one_page_even_as_a_shop():
    """A live test build gave a flower stall two catalogue pages, one never written, and paid a fix round for it."""
    stall = planned("service", style="shop")
    assert paths(pages.plan_site_pages(stall, "We sell seasonal bouquets.", guest=False)) == ["index.html"]
    for more in (planned(*FOUR, style="shop"), planned("price", "contact", style="shop")):
        assert pages.plan_site_pages(more, "x", guest=False) == more
