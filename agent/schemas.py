"""Data passed between the agents. Every LLM output is validated against one of these."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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


class MasterPlan(BaseModel):
    refusal: str = Field(
        default="",
        description="Empty unless the request must be refused; then a short reason for the user.",
    )
    site_name: str = ""
    style: str = Field(
        default="",
        description="The design style: clinic, shop, local or portfolio (see \"Design styles\")",
    )
    summary: str = ""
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
    content_notes: str = Field(default="", description="Facts the person gave; what is missing, never invented")
    photo_queries: list[str] = Field(
        default_factory=list,
        description="Up to 3 short English stock-photo searches for a new site without the person's own photos; for a shop with no products named, up to 6: the store first, then one per kind of thing sold",
    )
    useful_details: list[str] = Field(
        default_factory=list,
        description="Which of person, address, hours, prices, reviews, experience a page like this would gain from",
    )
    request_language: str = Field(
        default="",
        description="ISO 639-1 code of the language the person wrote their request in (e.g. fa, es, de, ja)",
    )
    interface_texts: InterfaceTexts = Field(
        default_factory=InterfaceTexts,
        description="The sentences under \"The person's language\", translated into request_language",
    )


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
        description="One of: request, links, mobile, placeholder, accessibility, safety, other"
    )
    path: str = Field(default="", description="File the issue is in, if any")
    detail: str = Field(description="What is wrong and what the fix should be")


class PhotoFit(BaseModel):
    """The answer to: does this stock photo fit the business? (agent/stock.py)"""

    fits: bool = Field(description="true only if the photo plainly shows something this business and topic is about")


class Reworded(BaseModel):
    id: int
    text: str


class Rewordings(BaseModel):
    """Sentences without a claim the person never made (agent/reword.py)."""

    texts: list[Reworded] = Field(default_factory=list)


class Review(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    summary: str = ""
    issues: list[Issue] = Field(default_factory=list)


class SafetyCheck(BaseModel):
    """A second, narrow look at a site the Reviewer flagged as unsafe."""

    unsafe: bool = Field(description="True only for impersonation, credential or payment collection, or a scam")
    reason: str = Field(default="", description="One short sentence: why (max 200 characters)")
