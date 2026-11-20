import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import notify
from ..db import get_db
from ..jobs import access, applied_on_for, find_duplicates, got_interview_after, own_cv
from ..models import JobApplication, JobShare, User
from ..schemas import JobCheckOut, JobIn, JobOut, JobPatch, JobShareIn, JobShareOut
from ..security import current_user
from .clients import local_today

router = APIRouter(prefix="/jobs", tags=["jobs"])
log = logging.getLogger("jobs")
NULLABLE_FIELDS = {"salary_min", "salary_max", "applied_on", "cv_id"}
NOT_SHARED = "Not shared with you"


async def owner_for(db: AsyncSession, user: User, owner: int | None, edit: bool = False) -> User:
    """Own job search, or someone else's that they share with this user; changes only when they help."""
    found = await access(db, user, owner)
    if found is None:
        raise HTTPException(404, NOT_SHARED)
    who, can_edit = found
    if edit and not can_edit:
        raise HTTPException(403, "You may only look at this job search")
    return who


async def _editable_job(db: AsyncSession, job_id: int, user: User) -> tuple[JobApplication, User]:
    """The application and its owner, if this user may change it (own, or helping the owner)."""
    job = await db.get(JobApplication, job_id)
    found = await access(db, user, job.user_id) if job is not None else None
    if job is None or found is None or not found[1]:
        raise HTTPException(404, "Job application not found")
    return job, found[0]


async def _check_cv(db: AsyncSession, owner: User, cv_id: int | None) -> None:
    if cv_id is not None and await own_cv(db, owner, cv_id) is None:
        raise HTTPException(422, "CV not found")


def _duplicate_error(matches: list[JobApplication]) -> HTTPException:
    found = [{"id": m.id, "company": m.company, "position": m.position, "status": m.status, "applied_on": str(m.applied_on or "")} for m in matches]
    return HTTPException(409, {"message": "This company or vacancy is already in the table", "matches": found})


async def _tell_owner(db: AsyncSession, owner: User, helper: User, job: JobApplication, what: str) -> None:
    """Push / Telegram to the owner when a helper added an application or changed its status."""
    if owner.id == helper.id:
        return
    name = helper.name or helper.username

    def build(t: dict, lang: str) -> dict:
        if what == "added":
            title, body = t["jobAdded"].format(name=name), f"{job.company} · {job.position}"
        else:
            title, body = t["jobStatus"].format(name=name), f"{job.company}: {t['jobStatuses'].get(job.status, job.status)}"
        return {"title": title, "body": body, "tag": f"job-{job.id}", "url": f"/{lang}/panel/jobs"}

    try:
        await notify.send(db, owner.id, "jobs", build)
    except Exception:  # noqa: BLE001 - a failed notification must not undo the change
        log.exception("job notification")


@router.get("", response_model=list[JobOut])
async def list_jobs(owner: int | None = Query(None), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    who = await owner_for(db, user, owner)
    query = select(JobApplication).where(JobApplication.user_id == who.id).order_by(JobApplication.updated_at.desc(), JobApplication.id.desc())
    return (await db.scalars(query)).all()


# ===== Sharing: each user decides who may see their job search, and who helps with it =====
@router.get("/shares", response_model=list[JobShareOut])
async def shares(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    others = (await db.scalars(select(User).where(User.id != user.id).order_by(User.name, User.username))).all()
    given = {s.viewer_id: s for s in (await db.scalars(select(JobShare).where(JobShare.owner_id == user.id))).all()}
    received = {s.owner_id: s for s in (await db.scalars(select(JobShare).where(JobShare.viewer_id == user.id))).all()}

    def level(s: JobShare | None) -> str:
        return "none" if s is None else "edit" if s.can_edit else "view"

    return [JobShareOut(id=u.id, username=u.username, name=u.name, mine=level(given.get(u.id)), theirs=level(received.get(u.id))) for u in others]


@router.put("/shares/{viewer_id}", status_code=204)
async def share(viewer_id: int, body: JobShareIn | None = None, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Let this person see my job search; edit = they also help (add and change applications)."""
    if viewer_id == user.id or await db.get(User, viewer_id) is None:
        raise HTTPException(404, "User not found")
    row = await db.get(JobShare, (user.id, viewer_id)) or JobShare(owner_id=user.id, viewer_id=viewer_id)
    row.can_edit = bool(body and body.edit)
    db.add(row)
    await db.commit()


@router.delete("/shares/{viewer_id}", status_code=204)
async def unshare(viewer_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.execute(delete(JobShare).where(JobShare.owner_id == user.id, JobShare.viewer_id == viewer_id))
    await db.commit()


@router.get("/check", response_model=JobCheckOut)
async def check_job(
    company: str = Query("", max_length=160), url: str = Query("", max_length=500), owner: int | None = Query(None),
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    return JobCheckOut(matches=await find_duplicates(db, await owner_for(db, user, owner), company, url))


@router.post("", response_model=JobOut, status_code=201)
async def create_job(body: JobIn, owner: int | None = Query(None), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Into my table, or into the table of someone I help (checked for duplicates in their table)."""
    who = await owner_for(db, user, owner, edit=True)
    await _check_cv(db, who, body.cv_id)
    if not body.allow_duplicate and (matches := await find_duplicates(db, who, body.company, body.url)):
        raise _duplicate_error(matches)
    data = body.model_dump(exclude={"allow_duplicate"})
    data["company"], data["position"] = body.company.strip(), body.position.strip()
    data["applied_on"] = applied_on_for(body.status, body.applied_on, await local_today(db, who))
    job = JobApplication(user_id=who.id, added_by=None if who.id == user.id else user.id, got_interview=got_interview_after(body.status, False), **data)
    db.add(job)
    await db.commit()
    await db.refresh(job)
    await _tell_owner(db, who, user, job, "added")
    return job


@router.patch("/{job_id}", response_model=JobOut)
async def update_job(job_id: int, body: JobPatch, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    job, who = await _editable_job(db, job_id, user)
    if "cv_id" in body.model_fields_set:
        await _check_cv(db, who, body.cv_id)
    before = job.status
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is not None or field in NULLABLE_FIELDS:
            setattr(job, field, value.strip() if isinstance(value, str) else value)
    if "status" in body.model_fields_set and "applied_on" not in body.model_fields_set:
        job.applied_on = applied_on_for(job.status, job.applied_on, await local_today(db, who))
    job.got_interview = got_interview_after(job.status, job.got_interview)
    await db.commit()
    await db.refresh(job)
    if job.status != before:
        await _tell_owner(db, who, user, job, "status")
    return job


@router.delete("/{job_id}", status_code=204)
async def delete_job(job_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Only the owner deletes; helpers can change the status (e.g. rejected) instead."""
    job = await db.get(JobApplication, job_id)
    if job is None or job.user_id != user.id:
        raise HTTPException(404, "Job application not found")
    await db.delete(job)
    await db.commit()
