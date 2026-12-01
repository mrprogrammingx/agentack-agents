"""Data passed between the agents. Every LLM output is validated against one of these."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PagePlan(BaseModel):
    path: str = Field(description="File path of the page, e.g. index.html or menu.html")
    title: str
    purpose: str
    sections: list[str] = Field(description="Sections of the page, top to bottom, with what each contains")


class MasterPlan(BaseModel):
    refusal: str = Field(
        default="",
        description="Empty unless the request must be refused; then a short reason for the user.",
    )
    site_name: str = ""
    summary: str = ""
    audience: str = ""
    language: str = Field(default="en", description="Language of the site content, e.g. en, pt")
    tone: str = ""
    color_palette: list[str] = Field(default_factory=list, description='e.g. "background #fdf8f3"')
    typography: str = Field(default="", description="System font stacks only; no web fonts")
    pages: list[PagePlan] = Field(default_factory=list)
    shared_files: list[str] = Field(default_factory=list, description="e.g. styles.css, script.js, logo.svg")
    must_include: list[str] = Field(
        default_factory=list, description="Concrete things the user asked for that the site must contain"
    )
    content_notes: str = Field(default="", description="Specific facts, names, prices, hours to use")


class SiteFile(BaseModel):
    path: str
    content: str
    encoding: Literal["utf8", "base64"] = "utf8"


class SiteFiles(BaseModel):
    files: list[SiteFile]


class Issue(BaseModel):
    category: str = Field(
        description="One of: request, links, mobile, placeholder, accessibility, safety, other"
    )
    path: str = Field(default="", description="File the issue is in, if any")
    detail: str = Field(description="What is wrong and what the fix should be")


class Review(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    summary: str = ""
    issues: list[Issue] = Field(default_factory=list)
