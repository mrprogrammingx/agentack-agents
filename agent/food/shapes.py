"""The large drawn shape of a first screen without a photo: one per kind of place, so two posters don't look alike.
Each is drawn in the look's own colours (--pop for the fills, the text colour for the lines)."""

import re
from math import cos, radians, sin

SHAPES = ("sun", "wheat", "cup", "bowl", "leaf", "flame", "glass", "arches")
BY_LOOK = {"morning": "sun", "garden": "leaf", "evening": "arches"}

# What the place is, by its own words. The earliest word in "Bakery and café" decides.
_KINDS = [(shape, re.compile(words, re.I)) for shape, words in (
    ("wheat", r"\bbaker|\bbread|\bpatisser|boulang|panader|padar|panific|\bforno\b|bäcker|baecker|konditor|пекар|булоч|хлеб|կոնդիտեր|հացատ|հաց\b|լավաշ|փուռ|نانوا|مخبز|(?<!\w)نان(?!\w)|\bfırın|\bpastry"),
    ("glass", r"\bwine|\bwinery|\bcocktail|\bpub\b|(?<!salad )(?<!juice )(?<!coffee )(?<!espresso )(?<!snack )(?<!milk )(?<!sushi )\bbar\b|\bвин|\bбар\b|գինի|գինու"),
    ("flame", r"\bgrill|\bsteak|\bbarbecue|\bbbq\b|\bkebab|\bsmokehouse|\bpizz|\bwood[- ]fired|\basador|гриль|шашлы|стейк|пицц|խորոված|գրիլ|پیتزا|کباب|مشاوي|كباب|بيتزا"),
    ("leaf", r"\bbrunch|\bvegan|\bvegetarian|\bsalad|\bjuice|\bsmoothie|\bhealthy|\bgarden|\bgreen\b|веган|салат|вегетар|բուսակեր|سالاد|گیاه|عصير|سلطة"),
    ("cup", r"\bcaf[eé]|\bcoffee|\btea\b|\bteahouse|\bespresso|\broaster|kaffee|кафе|кофе|чайн|սրճ|սուրճ|թեյ|کافه|قهوه|چای|مقهى|قهوة|\bkahve|cafeter"),
    ("bowl", r"\brestaurant|\bbistro|\btrattor|\bosteri|\beatery|\bdiner\b|\bkitchen|\bramen|\bnoodle|\bsoup|\bsushi|\btavern|restoran|lokanta|ресторан|столов|суп|ռեստորան|ճաշարան|خورشت|رستوران|مطعم|ristorante"),
)]


def pick(kind: str, said: str = "", look: str = "morning") -> str:
    """The shape for a place: from what it is called first, then from the owner's words, else the look's own."""
    for text in (kind, said):
        found = [(m.start(), shape) for shape, pattern in _KINDS if (m := pattern.search(text or ""))]
        if found:
            return min(found)[1]
    return BY_LOOK[look]


def _steam(xs, top, bottom) -> str:
    h = (bottom - top) / 2
    return "".join(f'<path class="m-line m-thick" d="M{x} {bottom}c-46-{h * .35:.0f} 46-{h * .65:.0f} 0-{h:.0f}s46-{h * .65:.0f} 0-{h:.0f}"/>' for x in xs)


def _wheat() -> str:
    out = ['<path class="m-line m-thick" d="M300 620V150"/>', '<path class="m-fill" d="M300 10C356 70 356 130 300 190C244 130 244 70 300 10Z"/>']
    for y in (150, 245, 340, 435):
        out.append(f'<path class="m-fill" d="M312 {y + 105}C312 {y + 20} 370 {y - 25} 470 {y - 30}C468 {y + 60} 410 {y + 105} 312 {y + 105}Z"/>'
                   f'<path class="m-fill" d="M288 {y + 105}C288 {y + 20} 230 {y - 25} 130 {y - 30}C132 {y + 60} 190 {y + 105} 288 {y + 105}Z"/>'
                   f'<path class="m-line" d="M312 {y + 105}L470 {y - 30}M288 {y + 105}L130 {y - 30}"/>')
    return "".join(out)


def _art(shape: str) -> str:
    if shape == "wheat":
        return _wheat()
    if shape == "cup":
        return ('<path class="m-line m-thick" d="M458 210h30a84 84 0 0 1 0 168h-50"/>'
                '<path class="m-fill" d="M30 160H470V290A220 220 0 0 1 30 290Z"/>'
                '<path class="m-line m-thick" d="M0 566H520"/><path class="m-line" d="M74 280a176 176 0 0 0 110 156"/>' + _steam((170, 250, 330), 10, 128))
    if shape == "bowl":
        return ('<path class="m-fill" d="M10 200H590A290 290 0 0 1 10 200Z"/><path class="m-line m-thick" d="M196 540H404"/>'
                '<path class="m-line" d="M36 262H564M64 320H536"/>' + _steam((210, 300, 390), 10, 166))
    if shape == "leaf":
        return ('<path class="m-fill" d="M40 560C40 270 270 40 560 40C560 330 330 560 40 560Z"/>'
                '<path class="m-line m-thick" d="M20 580C200 400 330 270 480 120"/>'
                '<path class="m-line" d="M170 430c-24-90 0-170 56-240M290 316c-14-70 6-130 50-180M196 408c90 14 170-6 236-60M312 292c70 10 130-8 180-50"/>')
    if shape == "flame":
        return ('<path class="m-fill" d="M318 10C340 150 500 220 500 390A200 200 0 0 1 100 390C100 290 170 250 186 150C232 180 250 220 256 262C312 200 330 110 318 10Z"/>'
                '<path class="m-line m-thick" d="M304 300C316 366 384 384 384 460A84 84 0 0 1 216 460C216 410 252 392 258 350C278 362 286 374 290 390"/>'
                '<path class="m-line" d="M60 390A240 240 0 0 0 540 390M24 390A276 276 0 0 0 576 390"/>')
    if shape == "glass":
        return ('<path class="m-fill" d="M150 190H450C452 300 390 366 300 366C210 366 148 300 150 190Z"/>'
                '<path class="m-line m-thick" d="M166 20H434C470 220 420 366 300 366C180 366 130 220 166 20ZM300 366V570M190 580H410"/>'
                '<path class="m-line" d="M206 60C196 130 196 190 208 240"/>')
    if shape == "arches":
        return "".join(f'<path class="m-line m-thick" d="M{300 - r} 620V300a{r} {r} 0 0 1 {2 * r} 0v320"/>' for r in (150, 215, 280)) + '<path class="m-fill" d="M215 620V300a85 85 0 0 1 170 0v320Z"/>'
    rays = [(cos(radians(a)), sin(radians(a))) for a in range(0, 360, 10)]
    return ('<circle cx="300" cy="300" r="170" class="m-fill"/>' + "".join(f'<circle cx="300" cy="300" r="{r}" class="m-line"/>' for r in (206, 246, 290))
            + '<path class="m-line" d="' + "".join(f"M{300 + 180 * x:.0f} {300 - 180 * y:.0f}L{300 + 290 * x:.0f} {300 - 290 * y:.0f}" for x, y in rays) + '"/>')


def svg(shape: str) -> str:
    return (f'<svg class="motif motif--{shape}" width="600" height="600" viewBox="0 0 600 600" preserveAspectRatio="xMidYMid meet" '
            f'aria-hidden="true" focusable="false">{_art(shape)}</svg>')
