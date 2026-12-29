"""Repairing a live site's hover, and nothing else (agent/repair.py)."""

from agent import repair
from agent.publisher import PublishResult
from agent.schemas import SiteFile

OLD = "/* x */\n.site-nav a:hover { background: var(--tint); }\n.other { color: red; }\n"
SITE = [SiteFile(path="index.html", content="<p>a</p>"), SiteFile(path="base.css", content=OLD),
        SiteFile(path="styles.css", content=":root { --bg:#1e120d; --tint:#f5ebe0; --ink:#f5ede0 }\n.a { b: c }")]


class Live:
    def __init__(self, files):
        self.files, self.put = files, None

    def read_site(self, site_id):
        return 4, self.files

    def replace_site(self, site_id, files, base_version=None):
        self.put = (files, base_version)
        return PublishResult(site_id=site_id, url="https://x", version=5)


def test_only_the_hover_and_the_tint_change_and_only_with_apply():
    live = Live(SITE)
    repair.main(["s1"], client=live)
    assert live.put is None
    repair.main(["s1", "--apply"], client=live)
    files, base = live.put
    new = {f.path: f.content for f in files}
    assert base == 4 and new["index.html"] == "<p>a</p>" and ".other { color: red; }" in new["base.css"] and "var(--tint)" not in new["base.css"]
    assert "--tint:#f5ebe0" not in new["styles.css"] and ".a { b: c }" in new["styles.css"]
    again = Live(files)
    repair.main(["s1", "--apply"], client=again)
    assert again.put is None


def test_an_uploaded_site_stays():
    live = Live([SiteFile(path="index.html", content="<p>a</p>"), SiteFile(path="styles.css", content=":root{--tint:#000;--ink:#000}")])
    repair.main(["s1", "--apply"], client=live)
    assert live.put is None
