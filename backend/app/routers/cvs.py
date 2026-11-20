from pathlib import PurePath
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import CV_MAX_BYTES, CV_MEDIA_TYPES, CVS_PER_USER
from ..db import get_db
from ..jobs import CvStats, cv_media_type, cv_stats, own_cv, visible_owner
from ..models import JobCv, User
from ..schemas import CvOut, CvPatch
from ..security import current_user

router = APIRouter(prefix="/jobs/cvs", tags=["jobs"])
NO_STATS = CvStats(0, 0, 0, 0)
TOO_LARGE = f"The file is larger than {CV_MAX_BYTES // (1024 * 1024)} MB"


def _cv_out(cv: JobCv, stats: CvStats) -> CvOut:
    return CvOut.model_validate(cv).model_copy(update=stats._asdict())


async def _own(db: AsyncSession, user: User, cv_id: int) -> JobCv:
    cv = await own_cv(db, user, cv_id)
    if cv is None:
        raise HTTPException(404, "CV not found")
    return cv


async def _read_upload(request: Request) -> bytes:
    declared = int(request.headers.get("content-length") or 0)
    if declared > CV_MAX_BYTES:
        raise HTTPException(413, TOO_LARGE)
    data = await request.body()
    if len(data) > CV_MAX_BYTES:
        raise HTTPException(413, TOO_LARGE)
    if not data:
        raise HTTPException(422, "The file is empty")
    return data


@router.get("", response_model=list[CvOut])
async def list_cvs(owner: int | None = Query(None), user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    who = await visible_owner(db, user, owner)  # someone else's CVs only if they share their job search
    if who is None:
        raise HTTPException(404, "Not shared with you")
    stats = await cv_stats(db, who)
    cvs = (await db.scalars(select(JobCv).where(JobCv.user_id == who.id).order_by(JobCv.created_at.desc(), JobCv.id.desc()))).all()
    return [_cv_out(cv, stats.get(cv.id, NO_STATS)) for cv in cvs]


@router.post("", response_model=CvOut, status_code=201)
async def upload_cv(
    request: Request,
    filename: str = Query(min_length=1, max_length=200),
    name: str = Query("", max_length=80),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    media_type = cv_media_type(filename)
    if media_type is None:
        raise HTTPException(415, f"Allowed files: {', '.join(CV_MEDIA_TYPES)}")
    if await db.scalar(select(func.count()).select_from(JobCv).where(JobCv.user_id == user.id)) >= CVS_PER_USER:
        raise HTTPException(409, f"At most {CVS_PER_USER} CVs")
    data = await _read_upload(request)
    cv = JobCv(user_id=user.id, name=name.strip() or PurePath(filename).stem[:80], filename=filename.strip(), media_type=media_type, size=len(data), data=data)
    db.add(cv)
    await db.commit()
    await db.refresh(cv, attribute_names=["id", "created_at"])
    return _cv_out(cv, NO_STATS)


@router.patch("/{cv_id}", response_model=CvOut)
async def update_cv(cv_id: int, body: CvPatch, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    cv = await _own(db, user, cv_id)
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is not None:
            setattr(cv, field, value.strip())
    await db.commit()
    return _cv_out(cv, (await cv_stats(db, user)).get(cv.id, NO_STATS))


@router.delete("/{cv_id}", status_code=204)
async def delete_cv(cv_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.delete(await _own(db, user, cv_id))
    await db.commit()


@router.get("/{cv_id}/file")
async def download_cv(cv_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    cv = await db.get(JobCv, cv_id)
    if cv is None or await visible_owner(db, user, cv.user_id) is None:
        raise HTTPException(404, "CV not found")
    data = await db.scalar(select(JobCv.data).where(JobCv.id == cv.id))
    disposition = f"inline; filename*=UTF-8''{quote(cv.filename)}"
    return Response(data, media_type=cv.media_type, headers={"Content-Disposition": disposition, "Cache-Control": "private, no-store"})
