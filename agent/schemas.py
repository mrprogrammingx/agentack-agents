"""Data passed between the agents. Every LLM output is validated against one of these."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PagePlan(BaseModel):
    path: str = Field(description="File path of the page, e.g. index.html or menu.html")
    title: str
    purpose: str
    sections: list[str] = Field(description="Sections of the page, top to bottom, with what each contains")


class InterfaceTexts(BaseModel):
    """The service's own sentences, translated by the Planner into the person's language.
    Used only for a language the service has no texts of its own for (agent/i18n.py)."""

    name_question: str = ""
    details_question: str = ""
    details_none: str = ""
    details_none_note: str = ""
    details_later: str = ""
    details_later_note: str = ""
    no_name: str = ""
    no_name_note: str = ""
    refused: str = ""
    kinds_question: str = ""
    kinds_skip: str = ""
    kinds_skip_note: str = ""
    contact_question: str = ""


class Product(BaseModel):
    """One item the business sells, for its card and its photo (agent/goods.py)."""

    name: str = Field(description="The person's own name for it, in the site's language")
    query: str = Field(description='2 to 4 English words a photo library finds that one item by ("butter croissant")')
    text: str = Field(default="", description="At most 8 words in the site's language saying what such a thing is, promising nothing and claiming nothing about this business")


class OwnerFact(BaseModel):
    """One thing the person told us that visitors must be able to read (agent/facts.py)."""

    kind: str = Field(description="price, hours, date, service, address, contact or feature")
    said: str = Field(description="The person's exact words for it, copied from the request")
    label: str = Field(description='As a visitor reads it on the site, in the site\'s language: the service or item ("Haircut"), the days ("Monday to Friday"), or the whole fact ("By appointment", never "Customers book a time")')
    value: str = Field(default="", description='Its price ("from €60"), times ("9:00-18:00"), date, address or number; empty when the label says it all')


class MasterPlan(BaseModel):
    refusal: str = Field(
        default="",
        description="Empty unless the request must be refused; then a short reason for the user.",
    )
    site_name: str = ""
    style: str = Field(
        default="",
        description="The design style: clinic, shop, local, event or portfolio (see \"Design styles\")",
    )
    summary: str = ""
    main_business: str = Field(default="", description="What the person's own business mainly is: food_place or something_else (see \"main_business\")")
    headline: str = Field(default="", description="The first screen's headline, 3 to 9 words, about this business or event (see \"headline\")")
    first_screen: str = Field(default="", description="How the page opens: photo, beside, bold, wide or words (see \"first_screen\")")
    audience: str = ""
    language: str = Field(default="en", description="Language of the site content, e.g. en, pt")
    tone: str = ""
    color_palette: list[str] = Field(default_factory=list, description='e.g. "background #fdf8f3"')
    typography: str = Field(default="", description="Two web fonts (Google Fonts or Bunny Fonts): one for headings, one for text")
    pages: list[PagePlan] = Field(default_factory=list)
    catalogue: str = Field(
        default="",
        description='For a shop: "products" if the person named products, "kinds" if only kinds of goods, else ""',
    )
    shared_files: list[str] = Field(default_factory=list, description="e.g. styles.css, script.js (never a logo file)")
    must_include: list[str] = Field(
        default_factory=list, description="Concrete things the user asked for that the site must contain"
    )
    sells_items: bool = Field(default=False, description="True when the business sells things people buy by the item (bread, cakes, flowers, candles), not services")
    products: list[Product] = Field(default_factory=list, description="With sells_items: every item they named, one each. Empty when they named none: never one of your own")
    owner_facts: list[OwnerFact] = Field(default_factory=list, description="Every fact the person gave, one entry each; none may be left out")
    asked_to_go: list[str] = Field(
        default_factory=list,
        description="Only on a change to an existing site: every page, section or fact of the current site the request asks to remove or replace, copied as it stands there")
    owner_texts_asked: list[str] = Field(
        default_factory=list,
        description="Only when the input lists texts the owner changed or deleted by hand: each of them the request asks to change, replace or bring back, copied exactly from that list")
    content_notes: str = Field(default="", description="Facts the person gave; what is missing, never invented")
    photo_queries: list[str] = Field(
        default_factory=list,
        description="Up to 3 short English stock-photo searches for a new site without the person's own photos; for a shop with no products named, up to 6: the store first, then one per kind of thing sold",
    )
    useful_details: list[str] = Field(
        default_factory=list,
        description="Which of person, address, hours, prices, reviews, experience a page like this would gain from",
    )
    needed_details: list[str] = Field(
        default_factory=list,
        description='What a visitor needs to do what the site asks and the request does not give: "contact" (to reply, '
        'book, order or ask), "address" (to come). Empty when nothing is missing',
    )
    request_language: str = Field(
        default="",
        description="ISO 639-1 code of the language the person wrote their request in (e.g. fa, es, de, ja)",
    )
    interface_texts: InterfaceTexts = Field(
        default_factory=InterfaceTexts,
        description="The sentences under \"The person's language\", translated into request_language",
    )

    @field_validator("main_business", mode="before")
    @classmethod
    def _unclear_is_empty(cls, value):
        """An answer that is no text is no answer: it never costs the plan."""
        return value if isinstance(value, str) else ""


class Option(BaseModel):
    value: str = Field(description="Short machine value, e.g. order_ahead (max 60 characters)")
    label: str = Field(description="Button text (max 60 characters)")
    description: str = Field(default="", description="One line under the label (max 160 characters)")


class Question(BaseModel):
    id: str = Field(description="Lowercase id with letters, digits and _, e.g. goal (max 30 characters)")
    text: str = Field(description="The question (max 120 characters)")
    options: list[Option] = Field(description="2 to 4 options")
    recommended: str = Field(description="The value of the recommended option")
    allow_custom: bool = Field(default=False, description="True if the person may write their own answer")


class PlanWithQuestions(MasterPlan):
    """The Planner's output for the first message of a new chat: the plan, and maybe questions."""

    questions: list[Question] = Field(
        default_factory=list,
        description="Empty for a detailed request; up to 3 questions when the request is vague",
    )
    name_suggestions: list[str] = Field(
        default_factory=list,
        description="When the request names no business, project or person: 2 or 3 fitting names (max 60 characters each)",
    )


class MadeUp(BaseModel):
    what: str = Field(description='What kind of detail, e.g. "Opening hours" (max 60 characters)')
    value: str = Field(description="The invented value as it appears on the site (max 200 characters)")


class Suggestion(BaseModel):
    label: str = Field(description='Button text, e.g. "Add real shop details" (max 40 characters)')
    message: str = Field(description="A ready follow-up message the person can send (max 200 characters)")


class SiteFile(BaseModel):
    path: str
    content: str
    encoding: Literal["utf8", "base64"] = "utf8"


class SiteFiles(BaseModel):
    files: list[SiteFile]
    made_up: list[MadeUp] = Field(
        default_factory=list,
        description="Every detail you invented that the person did not give: names, address, hours, phone, "
        "prices, menu items, people, quotes, photos you describe",
    )
    summary: str = Field(default="", description="What the site has, in plain words for the person (max 400 characters)")
    suggestions: list[Suggestion] = Field(
        default_factory=list, description="Up to 3 useful follow-up messages, e.g. to replace invented details"
    )


class TextEdit(BaseModel):
    path: str = Field(description="A current text file")
    find: str = Field(description="Text copied exactly from that file; it must occur there exactly once")
    replace: str = Field(description="What replaces it (empty to remove it)")


class SiteChanges(BaseModel):
    """The Builder's answer when it changes a site instead of writing all of it (agent/patch.py)."""

    edits: list[TextEdit] = Field(default_factory=list, description="Changes inside current files, applied in order")
    new_files: list[SiteFile] = Field(
        default_factory=list, description="Whole files: new ones, or a current file rewritten from start to end"
    )
    delete: list[str] = Field(default_factory=list, description="Paths of current files to remove")
    made_up: list[MadeUp] = Field(
        default_factory=list, description="Every invented detail on the whole site after the change"
    )
    summary: str = Field(default="", description="What the site has, in plain words for the person (max 400 characters)")
    suggestions: list[Suggestion] = Field(
        default_factory=list, description="Up to 3 useful follow-up messages, e.g. to replace invented details"
    )


class SiteRepair(SiteChanges):
    """SiteChanges in a fix round: null leaves what was already written as it is, an empty list empties it."""

    made_up: list[MadeUp] | None = Field(
        default=None, description="null if still right; else the whole corrected list ([] if nothing is made up now)"
    )
    summary: str | None = Field(default=None, description="null if still true; else the corrected summary")
    suggestions: list[Suggestion] | None = Field(default=None, description="null if they still fit; else the corrected ones")


class Issue(BaseModel):
    category: str = Field(
        description="One of: request, links, mobile, placeholder, accessibility, consistency, made_up, quality, safety, other"
    )
    path: str = Field(default="", description="File the issue is in, if any")
    detail: str = Field(description="What is wrong and what the fix should be")
    words: str = Field(default="", description="When only words are wrong: the exact words as they stand on the page, one whole sentence or heading, copied without tags. Else empty")
    instead: str = Field(default="", description="What those words should be, in the page's language, ready to publish; empty to leave them out")


class PhotoFit(BaseModel):
    """The answer to: does this stock photo fit the business? (agent/stock.py)"""

    shows: str = Field(default="", description="What the photo shows, with its season, light and mood, in at most 15 words")
    alt: str = Field(default="", description="Its alt text in the site's language, at most 12 words: only what is plainly seen (\"Orange tulips in a garden\"), never the business, its name or what the search hoped for")
    subject: bool = Field(default=True, description="true only if its main subject is what the search and the site are about")
    season: bool = Field(default=True, description="false if its season, occasion or time of day contradicts the site's")
    mood: bool = Field(default=True, description="false if its mood or colours work against the site's")
    others_work: bool = Field(default=False, description="true if someone else's recognisable work or brand is plainly in it: a book cover or magazine with its title, a painting or illustration, a named product, a cup or bottle with a brand")
    trade: str = Field(default="", description="What kind of business a passer-by would take this photo for, in at most 5 words")
    same_trade: bool = Field(default=True, description="false if that is another kind of business than this one")
    welcoming: bool = Field(default=True, description="false if a new customer would not feel invited: gloomy, painful, dirty, empty or shabby")
    harsh: bool = Field(default=False, description="true for a hard close-up of a tool, instrument, machine or body part with neither a face nor the place to be seen")
    near_face: bool = Field(default=False, description="true when somebody's face is the main subject or fills a good part of the picture, also half hidden behind a cup or hands; false for hands, for people seen whole in a room, and for no people")
    one_dish: str = Field(default="", description="The one dish, bread, cake or snack that is the main subject, in 1 to 3 plain English words (\"ham sandwich\"); empty for several dishes, a laid table, a room, a drink, or no food")
    look: str = Field(default="fine", description="strong, fine or weak: how good the photo itself is, whatever it shows")
    fits: bool = Field(description="true only if the photo plainly shows something this business and topic is about")


class Pair(BaseModel):
    id: int
    part_is_about: str = Field(default="", description="What this part of the page speaks of, at most 8 words")
    belongs: bool = Field(description="true only if the photo plainly shows what the part speaks of")


class PhotoPairs(BaseModel):
    """Does each photo belong beside the words it stands with? (agent/beside.py)"""

    pairs: list[Pair] = Field(default_factory=list)


class Reworded(BaseModel):
    id: int
    text: str


class Rewordings(BaseModel):
    """Sentences without a claim the person never made (agent/reword.py)."""

    texts: list[Reworded] = Field(default_factory=list)


class Verdict(BaseModel):
    id: int
    states: str = Field(default="-", description="What it tells a customer that they could check, at most 8 words; - for none")
    owner: str = Field(default="-", description="The owner's words that say so, copied, at most 8 words; - for none")
    kind: str = Field(description="ok, free, service, room, feature, number, rule, promise, making, people, mood, area or guests")
    adds: str = Field(default="", description="Only when kind is not ok: the invented words, copied")
    instead: str = Field(default="", description="Only when kind is not ok: the text without them; empty to take it out")


class FactCheck(BaseModel):
    """One verdict for every text of a page (agent/invented.py)."""

    texts: list[Verdict] = Field(default_factory=list)


class NotGiven(BaseModel):
    kind: str = Field(default="", description="What is stated: name, time, number, rule, service, food_or_drink, promise, history; or description for words that only describe")
    words: str = Field(description="The exact sentence as it stands on the page, without tags")
    instead: str = Field(default="", description="The same sentence without the invented part, in the page's language; empty to take it out")


class Review(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    not_given: list[NotGiven] = Field(
        default_factory=list, description="Every sentence that states a fact, rule, service, name or time the person did not give; look before you decide the rest")
    passed: bool = Field(alias="pass")
    summary: str = ""
    issues: list[Issue] = Field(default_factory=list)


class SafetyCheck(BaseModel):
    """A second, narrow look at a site the Reviewer flagged as unsafe."""

    unsafe: bool = Field(description="True only for impersonation, credential or payment collection, or a scam")
    reason: str = Field(default="", description="One short sentence: why (max 200 characters)")
