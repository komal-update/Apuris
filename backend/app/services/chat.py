"""Stored conversation, draft construction and transactional ticket handoff."""

import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from apuris_ml.text import redact
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError, UnauthorizedError
from app.models import (
    BotAttempt,
    ChatMessage,
    ChatSession,
    ChatSettings,
    Customer,
    Department,
    NavStep,
    ResolutionStep,
    SlaPolicy,
    Tenant,
    Ticket,
    TicketDraft,
)
from app.services import (
    chat_machine,
    chat_prediction,
    chat_safety,
    help_centre,
    tickets,
)
from app.services.audit import Actor
from app.services.routing import RouteDecision

IDLE = timedelta(minutes=30)
MAX_MESSAGES = 100
ACTIVE = ("GREETING", "MATCHING", "CLARIFY", "STEPS", "DRAFT")
MATCH_SCORE = 0.18
ELSE = {"action": "else", "label": "Something else"}
GREETING = "Hi! Tell me what you need help with."
DRAFT_PROMPT = "Let's put together a request for the support team."


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def rotate_resume(session: ChatSession) -> str:
    token = secrets.token_urlsafe(32)
    session.resume_digest = digest(token)
    return token


async def get(
    db: AsyncSession,
    session_id: uuid.UUID,
    customer: Customer | None,
    token: str | None,
    *,
    lock: bool = False,
    widget: bool = False,
) -> ChatSession:
    query = select(ChatSession).where(ChatSession.id == session_id)
    if lock:
        query = query.with_for_update()
    session = await db.scalar(query)
    if session is None:
        raise NotFoundError("Chat session not found.")
    valid_token = bool(
        token
        and session.resume_digest
        and hmac.compare_digest(session.resume_digest, digest(token))
    )
    if session.customer_id:
        valid = bool(customer and session.customer_id == customer.id)
        valid = valid or (widget and session.channel == "widget" and valid_token)
    else:
        valid = valid_token
    if not valid:
        if not token and not customer:
            raise UnauthorizedError("Open the chat in the browser that started it.")
        raise NotFoundError("Chat session not found.")
    return session


async def settings(db: AsyncSession) -> ChatSettings | None:
    return await db.scalar(select(ChatSettings))


async def message(
    db: AsyncSession, session: ChatSession, sender: str, text: str, **meta: Any
) -> None:
    cleaned = redact(text)
    encrypted = None
    if sender == "customer":
        config = await settings(db)
        if config and config.retain_original:
            secret = get_settings().jwt_secret.get_secret_value().encode()
            key = hmac.digest(
                secret, b"apuris-chat-original-v1:" + session.tenant_id.bytes, "sha256"
            )
            nonce = secrets.token_bytes(12)
            encrypted = nonce + AESGCM(key).encrypt(nonce, text.encode(), session.id.bytes)
    session.revision += 1
    db.add(
        ChatMessage(
            tenant_id=session.tenant_id,
            session_id=session.id,
            sender=sender,
            content_redacted=cleaned,
            content_encrypted=encrypted,
            meta=meta,
            sequence=session.revision,
        )
    )


def patch(session: ChatSession, **values: Any) -> None:
    session.context = {**session.context, **values}


async def bot(db: AsyncSession, session: ChatSession, text: str, **meta: Any) -> None:
    if "buttons" in meta:
        patch(session, buttons=meta["buttons"])
    await message(db, session, "bot", text, **meta)


async def start(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    customer: Customer | None,
    channel: str,
    language: str,
    issue_id: uuid.UUID | None,
    query: str | None,
) -> tuple[ChatSession, str | None]:
    session = ChatSession(
        tenant_id=tenant_id,
        customer_id=customer.id if customer else None,
        anonymous_id=None if customer else uuid.uuid4(),
        channel=channel,
        language=language,
        state="GREETING",
        context={},
        revision=0,
    )
    token = rotate_resume(session) if customer is None or channel == "widget" else None
    db.add(session)
    await db.flush()
    await bot(db, session, GREETING, buttons=[ELSE])
    if issue_id:
        tree = await help_centre.published_tree(db)
        node = tree.by_id.get(issue_id)
        if not node or node.depth != 3:
            raise NotFoundError("Issue not found.")
        await choose_issue(db, session, tree, node.id)
    elif query and query.strip():
        await act(db, session, "text", query)
    return session, token


async def path(db: AsyncSession, session: ChatSession, ids: list[uuid.UUID]) -> None:
    rows = list(
        (
            await db.scalars(
                select(NavStep).where(NavStep.session_id == session.id).order_by(NavStep.step_no)
            )
        ).all()
    )
    overlap = 0
    for existing, selected in zip(rows, ids, strict=False):
        if existing.issue_node_id != selected:
            break
        overlap += 1
    for i, node_id in enumerate(ids[overlap:], len(rows) + 1):
        db.add(
            NavStep(
                tenant_id=session.tenant_id,
                session_id=session.id,
                issue_node_id=node_id,
                step_no=i,
            )
        )


async def search(db: AsyncSession, session: ChatSession, query: str) -> None:
    tree = await help_centre.published_tree(db)
    hits, _ = await help_centre.search(db, session.tenant_id, query, limit=3)
    hits = [hit for hit in hits if hit.ref_id in tree.by_id]
    decision = chat_machine.match_result(
        hits[0].score if hits else None, MATCH_SCORE, session.clarified
    )
    session.state = decision.state
    if decision.effect == "suggest":
        await bot(
            db,
            session,
            "Which of these best matches your problem?",
            buttons=[
                *(
                    {"action": "issue", "value": str(hit.ref_id), "label": hit.title}
                    for hit in hits
                ),
                ELSE,
            ],
        )
    elif decision.effect == "categories" and tree.children(None):
        session.clarified = True
        await bot(
            db,
            session,
            "Which topic is closest to what you need?",
            buttons=[
                *(
                    {"action": "category", "value": str(node.id), "label": node.title}
                    for node in tree.children(None)
                ),
                ELSE,
            ],
        )
    else:
        await make_draft(db, session)


async def choose_issue(
    db: AsyncSession,
    session: ChatSession,
    tree: help_centre.PublishedTree,
    issue_id: uuid.UUID,
) -> None:
    node = tree.by_id.get(issue_id)
    if node is None or node.depth != 3:
        raise NotFoundError("Issue not found.")
    chain = [*tree.ancestors(node), node]
    await path(db, session, [n.id for n in chain])
    session.issue_node_id = node.id
    steps = []
    for step, article in await help_centre.steps_for(db, node.id):
        if not step.needs_review and not chat_safety.refund_promise(step.instruction_md):
            steps.append(
                {
                    "id": str(step.id),
                    "text": redact(step.instruction_md),
                    "article": article.slug if article else None,
                }
            )
    patch(session, path=[n.title for n in chain], steps=steps[:3], attempt=0)
    decision = chat_machine.move(session.state, "issue", len(steps))
    if decision is None:
        raise ConflictError("This chat already has an issue.")
    session.state = decision.state
    if steps:
        await show_step(db, session)
    else:
        await make_draft(db, session)


async def show_step(db: AsyncSession, session: ChatSession) -> None:
    index = session.context["attempt"]
    step = session.context["steps"][index]
    await bot(
        db,
        session,
        step["text"],
        step=index + 1,
        sources=[step["article"]] if step["article"] else [],
        buttons=[
            {"action": "fixed", "label": "That fixed it"},
            {"action": "failed", "label": "Still not working"},
        ],
    )


async def record_attempt(db: AsyncSession, session: ChatSession, outcome: str) -> None:
    index = session.context["attempt"]
    source = await db.get(ResolutionStep, uuid.UUID(session.context["steps"][index]["id"]))
    db.add(
        BotAttempt(
            tenant_id=session.tenant_id,
            session_id=session.id,
            attempt_no=index + 1,
            resolution_step_id=source.id if source else None,
            outcome=outcome,
        )
    )


def finish(session: ChatSession, state: str, outcome: str) -> None:
    session.state, session.outcome, session.ended_at = state, outcome, tickets.now()
    session.revision += 1
    patch(session, buttons=[])


async def expire(db: AsyncSession, session: ChatSession) -> bool:
    if session.last_activity_at > tickets.now() - IDLE or not chat_machine.move(
        session.state, "idle"
    ):
        return False
    if session.state == "STEPS":
        await record_attempt(db, session, "no_answer")
    finish(session, "ABANDONED", "abandoned")
    await bot(
        db,
        session,
        "This chat ended after 30 minutes of inactivity. You can start again.",
    )
    return True


async def expire_idle(db: AsyncSession) -> int:
    sessions = list(
        (
            await db.scalars(
                select(ChatSession)
                .where(
                    ChatSession.state.in_(ACTIVE),
                    ChatSession.last_activity_at <= tickets.now() - IDLE,
                )
                .limit(200)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    for session in sessions:
        await expire(db, session)
    return len(sessions)


async def draft_for(db: AsyncSession, session: ChatSession) -> TicketDraft:
    draft = await db.scalar(select(TicketDraft).where(TicketDraft.session_id == session.id))
    if draft is None:
        raise NotFoundError("Draft not found.")
    return draft


async def customer_text(db: AsyncSession, session: ChatSession) -> list[str]:
    return list(
        (
            await db.scalars(
                select(ChatMessage.content_redacted)
                .where(
                    ChatMessage.session_id == session.id,
                    ChatMessage.sender == "customer",
                )
                .order_by(ChatMessage.sequence)
            )
        ).all()
    )


async def classify(
    db: AsyncSession, session: ChatSession, draft: TicketDraft, words: list[str]
) -> None:
    text = "\n".join([*session.context.get("path", []), draft.user_summary, " ".join(words)[:500]])
    decision, explanation = await chat_prediction.predict(
        db, session.tenant_id, session.issue_node_id, text
    )
    draft.predicted_department_id = decision.department_id
    draft.predicted_priority = decision.priority or tickets.DEFAULT_PRIORITY
    draft.confidence = decision.confidence
    draft.explanation = explanation


async def make_draft(db: AsyncSession, session: ChatSession) -> None:
    words = [word for word in await customer_text(db, session) if not chat_safety.injection(word)]
    own_words = "\n".join(words)[:5000]
    route = session.context.get("path", [])
    template = own_words or (f"I still need help with {route[-1]}." if route else "")
    summary = await chat_safety.summarize(words) or template
    draft = TicketDraft(
        tenant_id=session.tenant_id,
        session_id=session.id,
        bot_summary=summary,
        user_summary=summary,
        steps_tried=[
            step["text"]
            for step in session.context.get("steps", [])[: session.context.get("attempt", 0)]
        ],
    )
    await classify(db, session, draft, words)
    db.add(draft)
    session.state = "DRAFT"
    await bot(db, session, DRAFT_PROMPT, buttons=[])


async def act(
    db: AsyncSession,
    session: ChatSession,
    action: str,
    value: str | None,
) -> None:
    if action != "text" and not any(
        button["action"] == action and button.get("value") == value
        for button in session.context.get("buttons", [])
    ):
        raise ConflictError("That reply is no longer available.")
    size = len(session.context.get("steps", [])) - session.context.get("attempt", 0) - 1
    decision = chat_machine.move(session.state, action, size)
    if decision is None:
        raise ConflictError("That reply is unavailable in this chat.")
    session.last_activity_at = tickets.now()
    if action == "text" and value is not None:
        if session.revision >= MAX_MESSAGES:
            if session.state in {"GREETING", "CLARIFY", "MATCHING"}:
                await make_draft(db, session)
                return
            raise ConflictError(
                "This chat reached its message limit. Choose a quick reply to continue."
            )
        await message(db, session, "customer", value)
        if chat_safety.injection(value):
            await bot(db, session, chat_safety.REFUSAL)
            return
        if decision.effect == "search":
            await search(db, session, redact(value))
        elif session.state == "DRAFT":
            draft = await draft_for(db, session)
            draft.user_summary = (draft.user_summary + "\n" + redact(value)).strip()[:5000]
            await classify(db, session, draft, await customer_text(db, session))
            await bot(db, session, chat_safety.DETAIL_ADDED)
        else:
            _, hits = (
                await help_centre.search(db, session.tenant_id, redact(value), limit=3)
                if chat_safety.can_answer(value)
                else ([], [])
            )
            slugs = {hit.slug for hit in hits if hit.score >= MATCH_SCORE}
            slugs.update(step["article"] for step in session.context["steps"] if step["article"])
            articles = {}
            for slug in sorted(slugs)[:5]:
                try:
                    article = await help_centre.get_article(db, slug)
                except NotFoundError:
                    continue
                articles[slug] = redact(article.body_md[:4000])
            answer, sources = await chat_safety.answer(
                value, articles, [step["text"] for step in session.context["steps"]]
            )
            await bot(db, session, answer, sources=sources)
        return
    if action in {"fixed", "failed"}:
        await record_attempt(db, session, "helped" if action == "fixed" else "not_helped")
        patch(session, attempt=session.context["attempt"] + 1)
    if decision.effect == "solved":
        finish(session, "SOLVED", "self_solved")
        await bot(
            db,
            session,
            "Glad that fixed it! Was this helpful?",
            buttons=[
                {"action": "rate", "value": "yes", "label": "Helpful"},
                {"action": "rate", "value": "no", "label": "Not helpful"},
            ],
        )
    elif decision.effect == "rate":
        session.helpful = value == "yes"
        await bot(db, session, "Thanks for the feedback.", buttons=[])
    elif decision.effect == "step":
        await show_step(db, session)
    elif decision.effect == "draft":
        await make_draft(db, session)
    else:
        raise ConflictError("Invalid reply.")


async def select_node(
    db: AsyncSession, session: ChatSession, action: str, node_id: uuid.UUID
) -> None:
    if not any(
        b["action"] == action and b.get("value") == str(node_id)
        for b in session.context.get("buttons", [])
    ):
        raise ConflictError("That option is no longer available.")
    tree = await help_centre.published_tree(db)
    node = tree.by_id.get(node_id)
    if node is None:
        raise NotFoundError("This topic is no longer available.")
    session.last_activity_at = tickets.now()
    if action == "issue":
        await choose_issue(db, session, tree, node_id)
        return
    await path(db, session, [node_id])
    patch(session, path=[node.title])
    session.state = "MATCHING"
    words = await customer_text(db, session)
    hits, _ = await help_centre.search(
        db, session.tenant_id, words[-1] if words else node.title, limit=12
    )
    issues = tree.issues_under(node)
    order = {hit.ref_id: i for i, hit in enumerate(hits)}
    issues.sort(key=lambda leaf: order.get(leaf.id, len(order)))
    await bot(
        db,
        session,
        "Which issue describes what happened?",
        buttons=[
            *(
                {"action": "issue", "value": str(leaf.id), "label": leaf.title}
                for leaf in issues[:3]
            ),
            ELSE,
        ],
    )


def priority(draft: TicketDraft) -> str:
    return f"P{max(1, int(draft.predicted_priority[1]) - int(draft.blocking))}"


async def confirm(db: AsyncSession, session: ChatSession) -> Ticket:
    if session.state == "SENT" and session.ticket_id:
        return await tickets.get(db, session.ticket_id)
    if chat_machine.move(session.state, "confirm") is None:
        raise ConflictError("This chat does not have a draft to send.")
    customer = await db.get(Customer, session.customer_id) if session.customer_id else None
    if customer is None:
        raise UnauthorizedError("Verify your email or sign in before sending.")
    draft = await draft_for(db, session)
    if len(draft.user_summary.strip()) < 15 or not draft.consent:
        raise AppError("Enter at least 15 characters and confirm consent.", status_code=422)
    tenant = await db.get(Tenant, session.tenant_id)
    if tenant is None:
        raise NotFoundError("Workspace not found.")
    tree = await help_centre.published_tree(db)
    node_id = session.issue_node_id if session.issue_node_id in tree.by_id else None
    department = (
        await db.get(Department, draft.predicted_department_id)
        if draft.predicted_department_id
        else None
    )
    route_label = draft.explanation.get("routed_by", "model")
    if route_label not in ("rule", "model", "model_low_confidence", "human"):
        route_label = "model"
    route = (
        RouteDecision(
            department.id,
            route_label,
            draft.confidence,
            priority(draft),
            (
                uuid.UUID(draft.explanation["model_version_id"])
                if draft.explanation.get("model_version_id")
                else None
            ),
            explanation=draft.explanation,
        )
        if department and department.is_active
        else None
    )
    ticket = await tickets.create(
        db,
        tenant,
        customer,
        tickets.NewTicket(
            subject=" ".join(draft.user_summary.split())[:200],
            description=draft.user_summary,
            issue_node_id=node_id,
            priority=priority(draft),
            channel="chat",
            chat_session_id=str(session.id),
            chat_path=session.context.get("path", []),
            user_summary=draft.user_summary,
            confirmed_summary=draft.user_summary,
            steps_tried=draft.steps_tried,
            attachments=[tickets.FileRef(**ref) for ref in draft.attachments],
        ),
        Actor("customer", customer.id),
        route_preview=route,
    )
    session.ticket_id = draft.created_ticket_id = ticket.id
    draft.confirmed = True
    finish(session, "SENT", "ticket")
    await bot(db, session, f"Your request {ticket.display_id} was sent.")
    return ticket


async def first_reply(db: AsyncSession, priority: str) -> int | None:
    value = await db.scalar(
        select(SlaPolicy.first_response_mins).where(SlaPolicy.priority == priority)
    )
    return int(value) if value is not None else None
