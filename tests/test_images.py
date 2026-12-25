"""The person's own images (Milestone 5, feature 5): type by bytes, metadata gone, resized, used. No network."""

import base64
import io
import json
import logging
import random
from dataclasses import replace

import pytest
from PIL import ExifTags, Image

from agent.checks import ACCOUNT_LIMITS, file_bytes
from agent.images import ImageError, prepare_images, sniff
from agent.schemas import MasterPlan, Review, SiteFile, SiteFiles
from agent.service import MAX_BODY_BYTES
from tests.fakes import TEST_KEY, TRIAL_LIMITS, guest_site, plan, review
from tests.test_service import AUTH, Env, error_code, parse_sse, types


def png_bytes(size=(320, 200), color=(200, 120, 40)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def noisy_jpeg(size=(2400, 1600), seed=1) -> bytes:
    rng = random.Random(seed)
    img = Image.frombytes("RGB", size, rng.randbytes(size[0] * size[1] * 3))
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=92)
    return buffer.getvalue()


def jpeg_with_gps(size=(300, 150), orientation=6) -> bytes:
    """A JPEG carrying a camera model, a GPS position and an orientation tag."""
    img = Image.new("RGB", size, (10, 120, 200))
    exif = img.getexif()
    exif[ExifTags.Base.Model] = "TestCam 3000"
    exif[ExifTags.Base.Orientation] = orientation
    exif[ExifTags.Base.ImageDescription] = "SECRET-EXIF-NOTE"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (38.0, 42.0, 30.0)
    gps[ExifTags.GPS.GPSLongitudeRef] = "W"
    gps[ExifTags.GPS.GPSLongitude] = (9.0, 8.0, 15.0)
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", exif=exif, quality=90)
    return buffer.getvalue()


def image_payload(name: str, role: str, data: bytes) -> dict:
    return {"name": name, "role": role, "data": base64.b64encode(data).decode()}


def prepared(data: bytes, role="photo", name="photo.jpg", limits=ACCOUNT_LIMITS, existing=None):
    return prepare_images([image_payload(name, role, data)], limits, existing)


def decoded(file: SiteFile) -> bytes:
    return base64.b64decode(file.content)


# ---- checking, cleaning, resizing ----------------------------------------------------------------

def test_type_comes_from_the_bytes():
    assert sniff(png_bytes()) == "png"
    assert sniff(jpeg_with_gps()) == "jpeg"
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buffer, "WEBP")
    assert sniff(buffer.getvalue()) == "webp"
    [(f, note)] = prepared(jpeg_with_gps(), name="actually-a-jpeg.png")  # the name doesn't matter
    assert f.path == "images/actually-a-jpeg.webp" and decoded(f)[8:12] == b"WEBP"


@pytest.mark.parametrize(
    "data",
    [
        b"GIF89a" + b"\x00" * 100,
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"%PDF-1.7 not an image",
        b"\x89PNG\r\n\x1a\n" + b"truncated garbage",  # the right magic, but not a real PNG
    ],
)
def test_wrong_or_broken_types_are_refused(data):
    with pytest.raises(ImageError) as exc:
        prepared(data)
    assert exc.value.code == "image_invalid"


def test_bad_base64_is_refused():
    with pytest.raises(ImageError) as exc:
        prepare_images([{"name": "a.png", "role": "logo", "data": "not base64!!"}], ACCOUNT_LIMITS)
    assert exc.value.code == "image_invalid"


def test_data_url_prefix_is_accepted():
    data = "data:image/png;base64," + base64.b64encode(png_bytes()).decode()
    [(f, _)] = prepare_images([{"name": "logo.png", "role": "logo", "data": data}], ACCOUNT_LIMITS)
    assert f.path == "images/logo.webp"


def test_more_than_40_megapixels_is_refused():
    buffer = io.BytesIO()
    Image.new("1", (6500, 6500)).save(buffer, "PNG")  # 42 megapixels, a small file
    with pytest.raises(ImageError) as exc:
        prepared(buffer.getvalue())
    assert exc.value.code == "image_invalid"


def test_exif_and_gps_are_removed_and_the_image_is_turned_upright():
    source = jpeg_with_gps((300, 150), orientation=6)
    with Image.open(io.BytesIO(source)) as original:
        assert original.getexif().get_ifd(ExifTags.IFD.GPSInfo)  # the input really has a location
    [(f, note)] = prepared(source)
    out = decoded(f)
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "WEBP"
        assert dict(img.getexif()) == {}
        assert "exif" not in img.info and "icc_profile" not in img.info and "xmp" not in img.info
        assert img.size == (150, 300)  # orientation 6 applied, then the tag dropped
    for marker in (b"Exif", b"TestCam", b"SECRET-EXIF-NOTE", b"XMP", b"GPS"):
        assert marker not in out
    assert (note.width, note.height) == (150, 300)


def test_resized_under_the_trial_limit():
    [(f, note)] = prepared(noisy_jpeg((3000, 2000)), limits=TRIAL_LIMITS)
    assert file_bytes(f) <= TRIAL_LIMITS.max_image_bytes == 512 * 1024
    assert max(note.width, note.height) <= 1600
    assert note.bytes == file_bytes(f)


def test_three_images_share_the_trial_budget():
    out = prepare_images(
        [image_payload(f"p{i}.jpg", "photo", noisy_jpeg((1600, 1200), seed=i)) for i in range(3)], TRIAL_LIMITS
    )
    sizes = [file_bytes(f) for f, _ in out]
    assert all(size <= TRIAL_LIMITS.max_image_bytes for size in sizes)
    assert sum(sizes) <= TRIAL_LIMITS.max_images_bytes
    assert [f.path for f, _ in out] == ["images/p0.webp", "images/p1.webp", "images/p2.webp"]


def test_ten_photos_fit_every_plans_limits():
    """The worst case: ten photos of pure noise, which don't compress at all."""
    photos = [image_payload(f"p{i}.jpg", "photo", noisy_jpeg((800, 600), seed=i)) for i in range(10)]
    for limits in (TRIAL_LIMITS, ACCOUNT_LIMITS, replace(ACCOUNT_LIMITS, kind="paid")):
        out = prepare_images(photos, limits)
        sizes = [file_bytes(f) for f, _ in out]
        assert len(sizes) == 10
        assert all(size <= limits.max_image_bytes for size in sizes), (limits.kind, sizes)
        assert sum(sizes) <= limits.max_images_bytes, (limits.kind, sum(sizes))
        # what is left of the whole site's size limit is enough for the pages and the stylesheets
        assert limits.max_site_bytes - sum(sizes) >= 500_000


def test_photos_that_would_pass_the_file_count_are_refused_before_publishing():
    pages = [SiteFile(path=f"p{i}.html", content="<p>x</p>") for i in range(12)]
    with pytest.raises(ImageError) as exc:
        prepare_images([image_payload(f"p{i}.png", "photo", png_bytes()) for i in range(10)], TRIAL_LIMITS, pages)
    assert exc.value.code == "image_too_large"  # 12 + 10 files is over the guest limit of 20
    prepare_images([image_payload(f"p{i}.png", "photo", png_bytes()) for i in range(8)], TRIAL_LIMITS, pages)


def test_a_logo_is_kept_smaller():
    [(_, note)] = prepared(png_bytes((2000, 1000)), role="logo", name="logo.png")
    assert (note.width, note.height) == (800, 400)


def test_safe_unique_names():
    out = prepare_images(
        [image_payload(n, "photo", png_bytes()) for n in ("Our Shop!.PNG", "our-shop.jpg", "???.png")], ACCOUNT_LIMITS
    )
    assert [f.path for f, _ in out] == ["images/our-shop.webp", "images/our-shop-2.webp", "images/image-3.webp"]


def test_a_full_site_has_no_room_for_more():
    big = SiteFile(path="images/old.webp", content=base64.b64encode(b"x" * (TRIAL_LIMITS.max_images_bytes - 5_000)).decode(), encoding="base64")
    with pytest.raises(ImageError) as exc:
        prepared(png_bytes(), limits=TRIAL_LIMITS, existing=[big])
    assert exc.value.code == "image_too_large"


# ---- through the service -------------------------------------------------------------------------

def post(env, message, images, chat_id=None):
    resp = env.client.post("/v1/build", json={"message": message, "chat_id": chat_id, "images": images}, headers=AUTH)
    return resp, parse_sse(resp.text) if resp.status_code == 200 else None


def test_role_reaches_the_builder_and_the_image_is_published(tmp_path):
    env = Env(tmp_path)
    env.script_build()
    resp, events = post(env, "a website for my bakery Padaria Sol", [image_payload("Shop.jpg", "our shop front at dawn", jpeg_with_gps())])
    assert resp.status_code == 200 and types(events)[-1] == "published"

    builder_prompt = env.llm.calls[1].prompt
    assert "## The person's images" in builder_prompt
    assert '- images/shop.webp: 150×300 px' in builder_prompt and 'role: "our shop front at dawn"' in builder_prompt
    assert base64.b64encode(jpeg_with_gps()).decode()[:40] not in builder_prompt  # never the image itself
    assert "images/shop.webp" in env.llm.calls[2].prompt  # the Reviewer checks it is used

    published = env.agentack.sites["site_1"]["files"]
    image = next(f for f in published if f["path"] == "images/shop.webp")
    assert image["encoding"] == "base64" and base64.b64decode(image["content"])[8:12] == b"WEBP"
    chat = env.client.get(f"/v1/chats/{events[0][1]['chat_id']}", headers=AUTH).json()
    assert chat["messages"][0]["images"] == [{"path": "images/shop.webp", "role": "our shop front at dawn"}]


def test_a_follow_up_image_replaces_one_with_the_same_name(tmp_path):
    env = Env(tmp_path)
    env.script_build()
    _, events = post(env, "Padaria Sol, a bakery", [image_payload("logo.png", "logo", png_bytes(color=(255, 0, 0)))])
    chat_id = events[0][1]["chat_id"]
    old = next(f for f in env.agentack.sites["site_1"]["files"] if f["path"] == "images/logo.webp")["content"]

    env.script_build("new logo")
    _, events = post(env, "use this new logo", [image_payload("logo.png", "logo", png_bytes(color=(0, 0, 255)))], chat_id)
    assert types(events)[-1] == "published"
    files = env.agentack.sites["site_1"]["files"]
    logos = [f for f in files if f["path"] == "images/logo.webp"]
    assert len(logos) == 1 and logos[0]["content"] != old


def test_images_wait_with_the_questions(tmp_path):
    from tests.test_questions import answer, ask

    env = Env(tmp_path)
    ask(env)
    _, events = post(env, "a website for my bakery Padaria Sol", [image_payload("logo.png", "logo", png_bytes())])
    assert types(events)[-1] == "questions"
    _, events = answer(env, events[0][1]["chat_id"], "skip")
    assert types(events)[-1] == "published"
    assert "images/logo.webp" in env.llm.calls[2].prompt  # the Builder, after the answers
    assert any(f["path"] == "images/logo.webp" for f in env.agentack.sites["site_1"]["files"])


def test_a_guest_site_with_ten_photos_fits_the_guest_rules(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, agent_guest_builds=True)
    env.llm.add((MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review()))
    # 10 files of about 450 KB: together under the 8 MiB body limit once in base64
    images = [image_payload(f"p{i}.jpg", "photo", noisy_jpeg((800, 600), seed=i)) for i in range(10)]
    _, events = post(env, "Padaria Sol, a bakery", images)
    assert types(events)[-1] == "published"
    files = [SiteFile(**f) for f in env.agentack.sites["site_1"]["files"]]
    assert len(files) <= TRIAL_LIMITS.max_files
    assert all(file_bytes(f) <= TRIAL_LIMITS.max_file_bytes for f in files)
    assert sum(file_bytes(f) for f in files) <= TRIAL_LIMITS.max_site_bytes
    assert sum(file_bytes(f) for f in files if f.path.startswith("images/")) <= TRIAL_LIMITS.max_images_bytes
    assert sum(f.path.startswith("images/") for f in files) == 10


def test_a_trial_site_with_an_image_fits_the_guest_rules(tmp_path):
    env = Env(tmp_path, keys={TEST_KEY: "trial"}, agent_guest_builds=True)
    env.llm.add((MasterPlan, plan()), (SiteFiles, guest_site()), (Review, review()))
    _, events = post(env, "Padaria Sol, a bakery", [image_payload("shop.jpg", "photo", noisy_jpeg((2000, 1500)))])
    assert types(events)[-1] == "published"
    image = next(f for f in env.agentack.sites["site_1"]["files"] if f["path"] == "images/shop.webp")
    assert len(base64.b64decode(image["content"])) <= 512_000
    assert "This is a guest or Free site" in env.llm.calls[1].prompt


@pytest.mark.parametrize(
    "data, code",
    [(b"GIF89a" + b"\x00" * 50, "image_invalid"), (b"hello", "image_invalid")],
)
def test_wrong_type_refused_before_any_llm_call(tmp_path, data, code):
    env = Env(tmp_path)
    resp, _ = post(env, "Padaria Sol, a bakery", [image_payload("x.png", "photo", data)])
    assert resp.status_code == 422 and error_code(resp) == code
    assert env.llm.calls == []


def test_more_than_ten_images(tmp_path):
    env = Env(tmp_path)
    resp, _ = post(env, "Padaria Sol, a bakery", [image_payload(f"{i}.png", "photo", png_bytes()) for i in range(11)])
    assert resp.status_code == 422 and error_code(resp) == "validation_error"
    assert env.llm.calls == []
    with pytest.raises(ImageError):  # and the function itself says no, whatever calls it
        prepare_images([image_payload(f"{i}.png", "photo", png_bytes()) for i in range(11)], ACCOUNT_LIMITS)


def test_ten_images_are_accepted_and_all_reach_the_builder_and_the_site(tmp_path):
    env = Env(tmp_path)
    env.script_build()
    images = [image_payload(f"photo-{i}.jpg", f"photo number {i}", noisy_jpeg((640, 480), seed=i)) for i in range(10)]
    resp, events = post(env, "Padaria Sol, a bakery", images)
    assert resp.status_code == 200 and types(events)[-1] == "published"
    for i in range(10):
        assert f"images/photo-{i}.webp" in env.llm.calls[1].prompt  # the Builder is told about every one
        assert f"photo number {i}" in env.llm.calls[1].prompt
    sent = {f["path"] for f in env.agentack.sites["site_1"]["files"]}
    assert {f"images/photo-{i}.webp" for i in range(10)} <= sent


def test_ten_images_sent_with_the_first_message_survive_the_questions(tmp_path):
    from tests.test_questions import answer, ask

    env = Env(tmp_path)
    ask(env)
    images = [image_payload(f"p{i}.png", "photo", png_bytes((300 + i, 200))) for i in range(10)]
    _, events = post(env, "Padaria Sol, a bakery", images)
    assert types(events)[-1] == "questions"
    _, events = answer(env, events[0][1]["chat_id"], "skip")
    assert types(events)[-1] == "published"
    sent = {f["path"] for f in env.agentack.sites["site_1"]["files"]}
    assert {f"images/p{i}.webp" for i in range(10)} <= sent


def test_a_follow_up_adds_photos_to_a_site_that_has_some(tmp_path):
    env = Env(tmp_path)
    env.script_build()
    first = [image_payload(f"a{i}.png", "photo", png_bytes((400, 300 + i))) for i in range(10)]
    _, events = post(env, "Padaria Sol, a bakery", first)
    env.script_build("more")
    more = [image_payload(f"b{i}.png", "photo", png_bytes((400, 300 + i))) for i in range(10)]
    _, events = post(env, "add these photos to the gallery", more, chat_id=events[0][1]["chat_id"])
    assert types(events)[-1] == "published"
    sent = {f["path"] for f in env.agentack.sites["site_1"]["files"]}
    assert {f"images/a{i}.webp" for i in range(10)} | {f"images/b{i}.webp" for i in range(10)} <= sent


def test_a_body_over_8_mib_is_413(tmp_path):
    env = Env(tmp_path, agent_allowed_origin="https://www.example.com")
    huge = "A" * (MAX_BODY_BYTES + 10)
    resp = env.client.post(
        "/v1/build",
        content=json.dumps({"message": "Padaria Sol, a bakery", "images": [{"name": "x.png", "role": "photo", "data": huge}]}),
        headers={**AUTH, "Content-Type": "application/json", "Origin": "https://www.example.com"},
    )
    assert resp.status_code == 413 and error_code(resp) == "payload_too_large"
    assert resp.headers["access-control-allow-origin"] == "https://www.example.com"
    assert env.llm.calls == []


def test_a_body_just_under_the_limit_is_read(tmp_path):
    env = Env(tmp_path)
    body = json.dumps({"message": "Padaria Sol, a bakery", "images": [{"name": "x.png", "role": "photo", "data": "A" * (MAX_BODY_BYTES - 200)}]})
    assert len(body) <= MAX_BODY_BYTES
    resp = env.client.post("/v1/build", content=body, headers={**AUTH, "Content-Type": "application/json"})
    assert resp.status_code == 422 and error_code(resp) == "image_invalid"  # read, then refused by type


def test_image_data_is_never_logged_or_sent(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    env = Env(tmp_path)
    env.script_build()
    data = jpeg_with_gps()
    _, events = post(env, "Padaria Sol, a bakery", [image_payload("shop.jpg", "photo", data)])
    published = next(f for f in env.agentack.sites["site_1"]["files"] if f["path"] == "images/shop.webp")["content"]
    sent = json.dumps(events)
    for secret in (base64.b64encode(data).decode()[:60], published[:60]):
        assert secret not in caplog.text and secret not in sent
