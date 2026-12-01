import base64

import pytest

from agent.checks import check_site, path_problem, resolve
from agent.schemas import SiteFile
from tests.fakes import page, site


def files_of(data: dict) -> list[SiteFile]:
    return [SiteFile(**f) for f in data["files"]]


def with_index(html: str) -> list[SiteFile]:
    files = files_of(site())
    files[0] = SiteFile(path="index.html", content=html)
    return files


def details(issues) -> str:
    return " | ".join(i.detail for i in issues)


def test_valid_site_passes():
    assert check_site(files_of(site())) == []


def test_index_required():
    files = [f for f in files_of(site()) if f.path != "index.html"]
    assert "index.html is required" in details(check_site(files))


def test_too_many_files():
    files = files_of(site()) + [SiteFile(path=f"p{i}.txt", content="x") for i in range(100)]
    assert "maximum is 100" in details(check_site(files))


def test_file_too_large():
    files = files_of(site()) + [SiteFile(path="big.txt", content="x" * (1024 * 1024 + 1))]
    assert "maximum is 1048576" in details(check_site(files))


def test_base64_size_and_validity():
    ok = SiteFile(path="a.png", content=base64.b64encode(b"x" * 10).decode(), encoding="base64")
    bad = SiteFile(path="b.png", content="not base64!!", encoding="base64")
    issues = check_site(files_of(site()) + [ok, bad])
    assert [i.path for i in issues] == ["b.png"]


@pytest.mark.parametrize(
    "path, expected",
    [
        ("index.html", None),
        ("img/logo.svg", None),
        ("/index.html", "relative"),
        ("a\\b.html", "relative"),
        ("../x.html", "'..'"),
        ("a//b.html", "empty segment"),
        (".env.txt", "hidden"),
        ("img/.secret.png", "hidden"),
        ("run.php", "extension not allowed"),
        ("noext", "extension not allowed"),
        ("a" * 256 + ".html", "segment is longer"),
        ("/".join(["abcdefghij"] * 100) + ".html", "longer than 1024"),
    ],
)
def test_path_rules(path, expected):
    problem = path_problem(path)
    if expected is None:
        assert problem is None
    else:
        assert expected in problem


def test_duplicate_paths():
    files = files_of(site()) + [SiteFile(path="styles.css", content="")]
    assert "duplicate" in details(check_site(files))


def test_broken_internal_link():
    html = page("Home", '<a href="menu.html">Menu</a>')
    assert 'points to "menu.html"' in details(check_site(with_index(html)))


def test_links_with_fragment_query_and_subfolders_resolve():
    files = files_of(site()) + [
        SiteFile(path="blog/post.html", content=page("Post", '<a href="../about.html#team">t</a>').replace(
            'href="styles.css"', 'href="../styles.css"').replace('src="script.js"', 'src="../script.js"').replace(
            'href="index.html"', 'href="../index.html"').replace('href="about.html"', 'href="../about.html"')),
    ]
    files[0] = SiteFile(path="index.html", content=page("Home", '<a href="blog/post.html?x=1">p</a><a href="#top">t</a>'))
    assert check_site(files) == []


def test_root_relative_link_rejected():
    html = page("Home", "").replace('href="styles.css"', 'href="/styles.css"')
    assert "root-relative" in details(check_site(with_index(html)))


def test_external_resources_rejected_but_outbound_links_allowed():
    html = page(
        "Home",
        '<img src="https://cdn.example.com/a.jpg" alt="a">'
        '<a href="https://example.com/">Partner</a>'
        '<a href="mailto:hello@example.com">Mail</a><a href="tel:+351000000000">Call</a>',
    ).replace("</head>", '<link rel="stylesheet" href="//fonts.example.com/css"></head>')
    text = details(check_site(with_index(html)))
    assert "cdn.example.com" in text
    assert "fonts.example.com" in text
    assert "Partner" not in text and "https://example.com/" not in text


def test_css_external_url_and_import_rejected_and_relative_url_checked():
    files = files_of(site())
    files[2] = SiteFile(
        path="styles.css",
        content="@import 'https://example.com/x.css';body{background:url(img/missing.svg)}"
        "h1{background:url(\"data:image/svg+xml,<svg/>\")}",
    )
    text = details(check_site(files))
    assert "https://example.com/x.css" in text
    assert "img/missing.svg" in text
    assert "data:" not in text


def test_forbidden_js_apis():
    files = files_of(site())
    files[3] = SiteFile(path="script.js", content="fetch('x'); localStorage.setItem('a','b'); document.cookie='a';")
    text = details(check_site(files))
    assert "fetch()" in text and "localStorage" in text and "cookies" in text


def test_inline_script_and_es_modules_rejected():
    html = page("Home", '<script type="module">import x from "./x.js";</script><script>new XMLHttpRequest()</script>')
    text = details(check_site(with_index(html)))
    assert 'type="module"' in text
    assert "ES module syntax" in text
    assert "XMLHttpRequest" in text


def test_missing_viewport_placeholder_and_password_field():
    html = page("Home", '<p>[Your business name]</p><input type="password" name="p">').replace(
        '<meta name="viewport" content="width=device-width, initial-scale=1">', ""
    )
    text = details(check_site(with_index(html)))
    assert "viewport" in text
    assert "placeholder" in text
    assert "password" in text


def test_lorem_ipsum_in_any_text_file():
    files = files_of(site()) + [SiteFile(path="notes.txt", content="Lorem ipsum dolor")]
    assert [i.path for i in check_site(files)] == ["notes.txt"]


def test_resolve():
    assert resolve("index.html", "about.html") == "about.html"
    assert resolve("blog/post.html", "../index.html") == "index.html"
    assert resolve("index.html", "blog/") == "blog/index.html"
    assert resolve("index.html", "./") == "index.html"
    assert resolve("index.html", "#top") is None
    assert resolve("index.html", "../../etc.html") == "../../etc.html"  # outside the site: never a file
