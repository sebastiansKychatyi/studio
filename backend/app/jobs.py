import re
import unicodedata
from datetime import date
from pathlib import PurePath
from typing import NamedTuple
from urllib.parse import urlsplit

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .constants import CV_MEDIA_TYPES, JOB_STATUS_FOUND, JOB_STATUS_OFFER, JOB_STATUS_REJECTED, JOB_STATUSES_AFTER_INTERVIEW
from .models import JobApplication, JobCv, JobShare, User

LEGAL_FORM_ENDINGS = (
    ("spol", "s", "r", "o"), ("sp", "z", "o", "o"), ("s", "r", "o"), ("a", "s"), ("b", "v"), ("co", "ltd"),
    ("sro",), ("as",), ("spol",), ("gmbh",), ("ltd",), ("limited",), ("llc",), ("inc",), ("corp",), ("corporation",), ("plc",),
    ("ag",), ("bv",), ("oy",), ("ab",), ("sa",), ("sas",), ("srl",), ("kft",), ("tov",), ("тов",), ("ооо",), ("co",),
)
LEGAL_FORM_PREFIXES = (("тов",), ("ооо",), ("tov",))
WORD = re.compile(r"[^\W_]+")


def _strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def _drop_ending(words: list[str]) -> bool:
    for ending in LEGAL_FORM_ENDINGS:
        if len(words) > len(ending) and tuple(words[-len(ending):]) == ending:
            del words[-len(ending):]
            return True
    return False


def _drop_prefix(words: list[str]) -> bool:
    for prefix in LEGAL_FORM_PREFIXES:
        if len(words) > len(prefix) and tuple(words[: len(prefix)]) == prefix:
            del words[: len(prefix)]
            return True
    return False


def company_key(name: str) -> str:
    words = WORD.findall(_strip_accents(name.casefold()))
    while _drop_ending(words) or _drop_prefix(words):
        pass
    return " ".join(words)


def url_key(url: str) -> str:
    text = url.strip()
    if not text:
        return ""
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = parts.netloc.lower().removeprefix("www.")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}"


async def find_duplicates(db: AsyncSession, user: User, company: str, url: str = "", exclude_id: int | None = None) -> list[JobApplication]:
    wanted_company, wanted_url = company_key(company), url_key(url)
    rows = (await db.scalars(select(JobApplication).where(JobApplication.user_id == user.id).order_by(JobApplication.id))).all()
    return [
        row for row in rows
        if row.id != exclude_id and ((wanted_company and company_key(row.company) == wanted_company) or (wanted_url and url_key(row.url) == wanted_url))
    ]


def applied_on_for(status: str, applied_on: date | None, today: date) -> date | None:
    return applied_on if applied_on is not None or status == JOB_STATUS_FOUND else today


def got_interview_after(status: str, got_interview: bool) -> bool:
    return got_interview or status in JOB_STATUSES_AFTER_INTERVIEW


def cv_media_type(filename: str) -> str | None:
    return CV_MEDIA_TYPES.get(PurePath(filename).suffix.lower())


async def access(db: AsyncSession, user: User, owner_id: int | None) -> tuple[User, bool] | None:
    """Whose job search and whether this user may change it: their own (yes), of someone who shares it
    with them (only if they help), else None."""
    if owner_id is None or owner_id == user.id:
        return user, True
    share = await db.get(JobShare, (owner_id, user.id))
    owner = await db.get(User, owner_id) if share is not None else None
    return (owner, share.can_edit) if owner is not None else None


async def visible_owner(db: AsyncSession, user: User, owner_id: int | None) -> User | None:
    """Whose job search this user may see: their own, or of someone who shares it with them (None = not allowed)."""
    found = await access(db, user, owner_id)
    return found[0] if found else None


async def own_cv(db: AsyncSession, user: User, cv_id: int) -> JobCv | None:
    cv = await db.get(JobCv, cv_id)
    return cv if cv is not None and cv.user_id == user.id else None


class CvStats(NamedTuple):
    sent: int
    interviews: int
    offers: int
    rejected: int


def _count_where(condition):
    return func.sum(case((condition, 1), else_=0))


async def cv_stats(db: AsyncSession, user: User) -> dict[int, CvStats]:
    query = (
        select(
            JobApplication.cv_id,
            _count_where(JobApplication.status != JOB_STATUS_FOUND),
            _count_where(JobApplication.got_interview),
            _count_where(JobApplication.status == JOB_STATUS_OFFER),
            _count_where(JobApplication.status == JOB_STATUS_REJECTED),
        )
        .where(JobApplication.user_id == user.id, JobApplication.cv_id.is_not(None))
        .group_by(JobApplication.cv_id)
    )
    return {cv_id: CvStats(*(int(n or 0) for n in counts)) for cv_id, *counts in (await db.execute(query)).all()}
