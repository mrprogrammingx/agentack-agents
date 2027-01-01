"""The one typed object a food site is rendered from (agent/food/render.py).

Every string is plain text: the renderer escapes it, so nothing here can add HTML, CSS or a link. Links are built
by code from the values (a phone number, a handle, an address); the only address taken as written is an https one."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LOOKS = ("morning", "garden", "evening")
_PATH = r"^images/[A-Za-z0-9_\-]+\.(?:webp|jpg|jpeg|png|avif)$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Photo(_Strict):
    path: str = Field(pattern=_PATH)
    alt: str = Field(default="", max_length=160, description="Only what is plainly seen")
    width: int = Field(ge=1, le=20000)
    height: int = Field(ge=1, le=20000)
    owner: bool = Field(default=False, description="True for the owner's own photo")
    strong: bool | None = Field(default=None, description="The photo check's judgement; None: nobody judged it")
    names_headline: bool = Field(default=False, description="A photo check said it shows exactly what the headline names")
    light: float | None = Field(default=None, ge=0, le=1, description="Measured by code (photos.facts); None: unknown")
    whole: bool = Field(default=False, description="Never cropped and never large on a first screen: a picture with words in it, or one that isn't about the place")
    plain: bool = Field(default=False, description="Measured by code: the subject stands on plain white (photos.cut_out)")


class Logo(_Strict):
    """The owner's logo with what code measured on it (agent/food/logo.py)."""

    path: str = Field(pattern=_PATH)
    width: int = Field(ge=1, le=20000)
    height: int = Field(ge=1, le=20000)
    says_name: bool = Field(default=False, description="The business name is written in it; False when nobody can tell")
    ground: str = Field(default="", description="The one colour it stands on, when it is not see-through")
    edges: list[tuple[str, float]] = Field(default_factory=list, description="The colours of its outline and their shares, when it is see-through")
    colour: str = Field(default="", description="Its strong colour, or empty")


class Item(_Strict):
    name: str = Field(min_length=1, max_length=90)
    price: str = Field(default="", max_length=30)
    text: str = Field(default="", max_length=160)
    photo: str = Field(default="", description="The path of a photo that shows exactly this item, or empty")


class Group(_Strict):
    title: str = Field(default="", max_length=60)
    items: list[Item] = Field(min_length=1, max_length=40)


class Hours(_Strict):
    days: str = Field(max_length=60)
    times: str = Field(max_length=60)


class Contact(_Strict):
    kind: Literal["phone", "whatsapp", "email", "instagram", "telegram", "website"]
    value: str = Field(max_length=120)


class FoodContent(_Strict):
    name: str = Field(min_length=1, max_length=90)
    language: str = Field(default="en", pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
    look: Literal["morning", "garden", "evening"] = "morning"
    shape: Literal["", "sun", "wheat", "cup", "bowl", "leaf", "flame", "glass", "arches"] = Field(default="", description="The poster's drawing (shapes.pick)")
    tone: str = Field(default="", description="One of the look's colour sets (looks.TONES); empty: its first")
    logos: list[Logo] = Field(default_factory=list, max_length=3)
    colour: str = Field(default="", pattern=r"^(?:#[0-9a-fA-F]{6})?$", description="Only a colour the owner asked for")
    kind: str = Field(default="", max_length=60, description="What the place is, e.g. \"Neighbourhood bakery\"")
    headline: str = Field(default="", max_length=90)
    intro: str = Field(default="", max_length=240)
    items_title: str = Field(default="", max_length=60)
    groups: list[Group] = Field(default_factory=list, max_length=12)
    about_title: str = Field(default="", max_length=80)
    about: list[str] = Field(default_factory=list, max_length=4, description="Paragraphs, only from the owner's facts")
    features: list[str] = Field(default_factory=list, max_length=8, description="Short facts, e.g. \"Dogs welcome\"")
    address: str = Field(default="", max_length=160)
    map_url: str = Field(default="", max_length=500, description="Only a map link the owner gave")
    hours: list[Hours] = Field(default_factory=list, max_length=7)
    contacts: list[Contact] = Field(default_factory=list, max_length=6)
    photos: list[Photo] = Field(default_factory=list, max_length=20)
    hero_photo: str = Field(default="", description="Path of the photo for the first screen, or empty")
    place_photo: str = Field(default="", description="Path of the photo beside the words about the place, or empty")
    moment: str = Field(default="", max_length=80, description="One fact of the owner's worth very large words, or empty")
    moment_photo: str = Field(default="", description="Path of a wide photo behind those words, or empty")
    examples_note: str = Field(default="", max_length=120, description="The line over a list with example prices or items")
