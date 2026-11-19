from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..jobs import applied_on_for, find_duplicates, got_interview_after, own_cv
from ..models import JobApplication, User
from ..schemas import JobCheckOut, JobIn, JobOut, JobPatch
from ..security import current_user
from .clients import local_today

router = APIRouter(prefix="/jobs", tags=["jobs"])
NULLABLE_FIELDS = {"salary_min", "salary_max", "applied_on", "cv_id"}


async def _own_job(db: AsyncSession, job_id: int, user: User) -> JobApplication:
    job = await db.get(JobApplication, job_id)
    if job is None or job.user_id != user.id:
        raise HTTPException(404, "Job application not found")
    return job


async def _check_cv(db: AsyncSession, user: User, cv_id: int | None) -> None:
    if cv_id is not None and await own_cv(db, user, cv_id) is None:
        raise HTTPException(422, "CV not found")


def _duplicate_error(matches: list[JobApplication]) -> HTTPException:
    found = [{"id": m.id, "company": m.company, "position": m.position, "status": m.status, "applied_on": str(m.applied_on or "")} for m in matches]
    return HTTPException(409, {"message": "This company or vacancy is already in the table", "matches": found})


@router.get("", response_model=list[JobOut])
async def list_jobs(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    query = select(JobApplication).where(JobApplication.user_id == user.id).order_by(JobApplication.updated_at.desc(), JobApplication.id.desc())
    return (await db.scalars(query)).all()


@router.get("/check", response_model=JobCheckOut)
async def check_job(
    company: str = Query("", max_length=160), url: str = Query("", max_length=500),
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    return JobCheckOut(matches=await find_duplicates(db, user, company, url))


@router.post("", response_model=JobOut, status_code=201)
async def create_job(body: JobIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await _check_cv(db, user, body.cv_id)
    if not body.allow_duplicate and (matches := await find_duplicates(db, user, body.company, body.url)):
        raise _duplicate_error(matches)
    data = body.model_dump(exclude={"allow_duplicate"})
    data["company"], data["position"] = body.company.strip(), body.position.strip()
    data["applied_on"] = applied_on_for(body.status, body.applied_on, await local_today(db, user))
    job = JobApplication(user_id=user.id, got_interview=got_interview_after(body.status, False), **data)
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


@router.patch("/{job_id}", response_model=JobOut)
async def update_job(job_id: int, body: JobPatch, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    job = await _own_job(db, job_id, user)
    if "cv_id" in body.model_fields_set:
        await _check_cv(db, user, body.cv_id)
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is not None or field in NULLABLE_FIELDS:
            setattr(job, field, value.strip() if isinstance(value, str) else value)
    if "status" in body.model_fields_set and "applied_on" not in body.model_fields_set:
        job.applied_on = applied_on_for(job.status, job.applied_on, await local_today(db, user))
    job.got_interview = got_interview_after(job.status, job.got_interview)
    await db.commit()
    await db.refresh(job)
    return job


@router.delete("/{job_id}", status_code=204)
async def delete_job(job_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.delete(await _own_job(db, job_id, user))
    await db.commit()
