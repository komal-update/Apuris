import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints


class IssueLink(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    description: str = ""


class CategoryCard(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    description: str
    icon: str | None
    issue_count: int
    top_issues: list[IssueLink] = Field(description="The category's first three issues")


class HelpHome(BaseModel):
    has_tree: bool = Field(description="False until the company publishes a tree")
    categories: list[CategoryCard]


class GroupSection(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    issues: list[IssueLink]


class NodeRef(BaseModel):
    slug: str
    title: str


class CategoryPage(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    description: str
    groups: list[GroupSection]


class ArticleRef(BaseModel):
    slug: str
    title: str


class PublicStep(BaseModel):
    step_no: int
    instruction_md: str
    article: ArticleRef | None


class IssuePage(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    description: str
    category: NodeRef
    group: NodeRef
    steps: list[PublicStep]
    related_articles: list[ArticleRef]


class RelatedIssue(BaseModel):
    slug: str
    title: str
    context: str


class ArticlePage(BaseModel):
    slug: str
    title: str
    body_md: str
    updated_at: datetime
    related_issues: list[RelatedIssue]


class TreeIssue(BaseModel):
    id: uuid.UUID
    slug: str
    title: str


class TreeGroup(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    issues: list[TreeIssue]


class TreeCategory(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    groups: list[TreeGroup]


class PublicTree(BaseModel):
    categories: list[TreeCategory]


class SearchResult(BaseModel):
    slug: str
    title: str
    context: str = Field(description="Issues: 'Category \u203a Group'")
    excerpt: str
    score: float


class SearchResults(BaseModel):
    query: str
    issues: list[SearchResult]
    articles: list[SearchResult]


SessionId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]


class HelpEventIn(BaseModel):
    type: Literal["issue_view", "step_helped", "step_not_helped"]
    issue_id: uuid.UUID
    step_no: int | None = Field(default=None, ge=1, le=3)
    session_id: SessionId | None = None


class Accepted(BaseModel):
    status: Literal["accepted"] = "accepted"
