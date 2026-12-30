"""A shop comes out with 4 to 6 pages, each with real content: the page list, thin pages left out, cut-off answers
never used. Tests named test_real_* draw in Chromium (the server image)."""

import httpx
import pytest

from agent import pages, render, structure
from agent.llm import LLMError
from agent.pipeline import run_pipeline
from agent.schemas import MasterPlan, Review, SiteFiles
from tests.fakes import FONTS, FakeAgenTack, FakeLLM, plan as plan_dict, review
from tests.test_llm import client
from tests.test_site_fixes_4 import MODELS, f

SAID = ("A website for my shop Lumen and Clay. We sell candles and ceramics. People order on WhatsApp +000 0000000 "
        "or call.")
WA, TEL = "https://wa.me/0000000000", "tel:+0000000000"
BUTTONS = f'<div class="actions"><a class="button" href="{WA}">Order on WhatsApp</a></div>'
NAV = [("index.html", "Home"), ("products.html", "What we carry"), ("about.html", "About"),
       ("how-to-order.html", "How to order"), ("contact.html", "Contact")]
BAND = f'<section class="section order-band"><h2>Order on WhatsApp</h2><p>Send us a message.</p>{BUTTONS}</section>'
BODIES = {
    "index.html": f'<section class="hero"><h1>Candles and ceramics</h1><p class="lead">Order by message.</p>{BUTTONS}'
                  f'</section>{BAND}',
    "products.html": f'<section class="section"><h1>What we carry</h1>{BUTTONS}</section><section class="section">'
                     '<h2>Kinds</h2><ul class="tiles"><li class="tile"><h3>Candles</h3></li><li class="tile">'
                     '<h3>Ceramics</h3></li></ul></section>',
    "about.html": f'<section class="section"><h1>About Lumen and Clay</h1><p>We sell candles and ceramics.</p>{BUTTONS}'
                  f'</section>{BAND}',
    "how-to-order.html": f'<section class="section"><h1>How to order</h1>{BUTTONS}</section><section class="section">'
                         '<h2>Steps</h2><ol class="steps"><li><h3>Message</h3></li><li><h3>Confirm</h3></li></ol>'
                         '</section>',
    "contact.html": f'<section class="section"><h1>Contact</h1>{BUTTONS}</section><section class="section">'
                    f'<h2>Call us</h2><div class="actions"><a class="button button--ghost" href="{TEL}">Call</a></div>'
                    '</section>',
}
CARDS = '<div class="grid"><div class="card"><p>Candles</p></div><div class="card"><p>Ceramics</p></div></div>'
THIN = '<section class="section"><h1>Delivery</h1><p>Ask us.</p></section>'


def html(path: str, body: str, nav=NAV) -> str:
    items = "".join(f'<li><a href="{p}">{t}</a></li>' for p, t in nav)
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
        f'initial-scale=1"><title>{path} | Lumen and Clay</title><meta name="description" content="Candles and '
        f'ceramics."><link rel="stylesheet" href="{FONTS}"><link rel="stylesheet" href="base.css">'
        '<link rel="stylesheet" href="styles.css"></head><body><a class="skip-link" href="#main">Skip</a>'
        '<header class="site-header"><div class="container"><a class="brand" href="index.html">Lumen and Clay</a>'
        f'<nav class="site-nav"><ul>{items}</ul></nav></div></header><main id="main">{body}</main>'
        '<footer class="site-footer"><div class="container"><a class="brand" href="index.html">Lumen and Clay</a>'
        f'<nav aria-label="Footer"><ul>{items}</ul></nav></div></footer></body></html>'
    )


def built(bodies=BODIES, nav=NAV) -> dict:
    files = [{"path": p, "content": html(p, b, nav), "encoding": "utf8"} for p, b in bodies.items()]
    return {"files": [*files, {"path": "styles.css", "content": ":root { --radius: 12px; }", "encoding": "utf8"}]}


def shop_plan(*paths: str, **kw) -> dict:
    listed = [{"path": p, "title": t, "purpose": t, "sections": ["x"]} for p, t in paths] if paths else []
    return plan_dict(site_name="Lumen and Clay", style="shop", pages=listed, must_include=[], **kw)


def run(llm):
    events = list(run_pipeline(SAID, llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published", events[-1]
    return {x.path: x.content for x in events[-1].files}, events


def test_a_five_page_shop_passes_every_check_and_is_published_whole():
    llm = FakeLLM([(MasterPlan, shop_plan(*NAV, catalogue="kinds")), (SiteFiles, built()), (Review, review())])
    files, events = run(llm)
    assert sorted(p for p in files if p.endswith(".html")) == sorted(BODIES)
    assert [e.data["problems"] for e in events if e.type == "checks"] == [[]]
    assert events[[e.type for e in events].index("plan")].data["pages"] == [t for _, t in NAV]


def test_a_thin_page_is_asked_for_again_then_left_out_with_every_link_to_it():
    nav = [*NAV, ("delivery.html", "Delivery")]
    bodies = {**BODIES, "delivery.html": THIN}
    site = (SiteFiles, built(bodies, nav))
    llm = FakeLLM([(MasterPlan, shop_plan(*nav, catalogue="kinds")), site, (Review, review())])
    files, _ = run(llm)
    assert "delivery.html" not in files and "about.html" in files
    assert all("delivery.html" not in c for p, c in files.items() if p.endswith(".html"))
    assert llm.schemas == ["MasterPlan", "SiteFiles", "Review"]  # code leaves the page out: no paid round for it


@pytest.mark.parametrize("body, lacks", [
    ('<section class="section"><p>x</p>' + BUTTONS + "</section>" + BAND, "heading"),
    (f'<section class="section"><h1>A</h1>{BUTTONS}</section><section class="section"><h2>B</h2></section>', "two"),
    ('<section class="section"><h1>A</h1><ol class="steps"><li><h3>1</h3></li></ol></section>'
     '<section class="section"><img src="a.webp" alt=""></section>', "a way"),
])
def test_what_makes_a_page_thin(body, lacks):
    missing = pages.thinness(html("about.html", body), "about.html", {"about.html"})
    assert len(missing) == 1 and lacks in missing[0]


def test_a_shop_with_no_contact_gets_home_the_catalogue_and_about():
    said = "A website for my shop Lumen and Clay. We sell candles and ceramics."
    kinds = BODIES["products.html"].replace(f"<h1>What we carry</h1>{BUTTONS}", "<h1>What we carry</h1>" + CARDS)
    about = f'<section class="section"><h1>About</h1>{CARDS}</section><section class="section"><h2>More</h2>{CARDS}</section>'
    nav = NAV[:3]
    bodies = {"index.html": kinds, "products.html": kinds, "about.html": about}
    llm = FakeLLM([(MasterPlan, shop_plan(catalogue="kinds")), (SiteFiles, built(bodies, nav)), (Review, review())])
    events = list(run_pipeline(said, llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    assert events[-1].type == "published", events[-1]
    assert sorted(x.path for x in events[-1].files if x.path.endswith(".html")) == sorted(bodies)
    assert events[[e.type for e in events].index("plan")].data["pages"][1:] == ["What we carry", "About"]


def test_the_summary_does_not_name_a_removed_page():
    nav = [*NAV, ("delivery.html", "Delivery")]
    site = built({**BODIES, "delivery.html": THIN}, nav)
    site["summary"] = "A shop site about candles. It has Home and Delivery pages. Order by message."
    llm = FakeLLM([(MasterPlan, shop_plan(*nav, catalogue="kinds")), (SiteFiles, site), (Review, review())])
    events = list(run_pipeline(SAID + " We deliver.", llm=llm, agentack=FakeAgenTack().client(), models=MODELS))
    text = next(e.data["text"] for e in events if e.type == "summary")
    assert "Delivery" not in text and "A shop site about candles. Order by message." in text
    assert pages.without_pages("All about candles.", ["About"]) == "All about candles."


def test_dropping_goes_on_while_a_page_only_led_to_a_dropped_one():
    via = ('<section class="section"><h1>A</h1><div class="actions"><a class="button" href="contact.html">Order</a>'
           '</div></section><section class="section"><img src="a.webp" alt=""></section>')
    files = [f("index.html", html("index.html", BODIES["index.html"])), f("about.html", html("about.html", via)),
             f("contact.html", html("contact.html", THIN))]
    out, gone = pages.drop_thin_pages(files)
    assert gone == ["contact.html", "about.html"] and [x.path for x in out] == ["index.html"]
    assert structure.menu_links(structure.tree(out[0].content))[0].attrs["href"] == "index.html"
    assert "about.html" not in out[0].content and "contact.html" not in out[0].content


def planned(said: str, catalogue: str, *extra, language="en") -> list[str]:
    plan = MasterPlan.model_validate(shop_plan(*extra, language=language))
    return [p.path for p in pages.plan_shop_pages(plan, said, catalogue).pages]


def test_the_page_list_of_a_shop():
    five = ["index.html", "products.html", "about.html", "how-to-order.html", "contact.html"]
    assert planned(SAID, "kinds") == five
    delivery, faq = ("delivery.html", "Delivery"), ("faq.html", "FAQ")
    assert planned(SAID + " We deliver by courier.", "kinds", delivery) == [*five, "delivery.html"]
    assert planned(SAID + " Returns within a week.", "kinds", faq) == [*five, "faq.html"]
    assert planned(SAID, "kinds", delivery, faq) == five  # planned without facts
    assert planned(SAID + " We deliver by courier.", "kinds") == five  # facts, but not planned
    assert planned("A website for my shop. Order on @example_shop", "") == [
        "index.html", "about.html", "how-to-order.html", "contact.html"]
    assert planned("A website for my shop, we sell candles", "kinds") == ["index.html", "products.html", "about.html"]
    for one in ("I want a one-page site for my shop", "A landing page for my shop", "یک صفحه برای فروشگاهم"):
        assert planned(one + " +000 0000000", "kinds") == ["index.html"]


def test_invented_pages_go_named_ones_stay_and_the_cap_is_eight():
    extra = [("index.html", "Home"), ("faq.html", "FAQ"), ("history.html", "Our history"), ("gallery.html", "Gallery")]
    got = planned(SAID + " Add a gallery.", "kinds", *extra)
    assert "gallery.html" in got and "history.html" not in got and "faq.html" not in got
    many = [(f"p{i}.html", f"Gallery {i}") for i in range(9)]
    assert len(planned(SAID + " Add a gallery.", "kinds", *many)) == 8


def test_the_catalogue_is_titled_by_what_the_person_named():
    for catalogue, title in (("products", "Products"), ("kinds", "What we carry")):
        plan = MasterPlan.model_validate(shop_plan(("products.html", "Shop")))
        assert pages.plan_shop_pages(plan, SAID, catalogue).pages[1].title == title


@pytest.mark.parametrize("streamed", [False, True])
def test_an_answer_cut_at_the_token_cap_is_never_used(streamed):
    whole = '{"files": []}'  # even text that parses: the model says it was cut

    def handler(request):
        if streamed:
            import json
            chunk = {"choices": [{"delta": {"content": whole}, "finish_reason": "length"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": whole}, "finish_reason": "length"}]})

    llm, _ = client(handler)
    with pytest.raises(LLMError) as error:
        llm.chat("m", "s", [{"role": "user", "content": "u"}], SiteFiles, on_text=(lambda *a: None) if streamed else None)
    assert error.value.code == "llm_invalid_output"


def test_real_a_five_page_shop_passes_the_drawn_check(real_browser):
    llm = FakeLLM([(MasterPlan, shop_plan(*NAV, catalogue="kinds")), (SiteFiles, built()), (Review, review())])
    files, _ = run(llm)
    site = [f(p, c) for p, c in files.items() if p.endswith((".html", ".css"))]
    assert [i for i in render.check_pages(site) if i.category == render.BROKEN] == []
