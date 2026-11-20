import secrets
from datetime import datetime
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .constants import (
    WORK_CODE_IN, WORK_CODE_KINDS, WORK_CODE_OUT, WORK_CODE_TOKEN_BYTES, WORK_RANGE_MAX_DAYS,
    WORK_SCAN_ALREADY_IN, WORK_SCAN_IN, WORK_SCAN_NOT_IN, WORK_SCAN_OUT,
)
from .models import User, WorkCode, WorkShift
from .sync import as_utc, utcnow


class ScanOutcome(NamedTuple):
    result: str
    shift: WorkShift | None


async def codes_of(db: AsyncSession, user: User) -> dict[str, str]:
    rows = (await db.scalars(select(WorkCode).where(WorkCode.user_id == user.id))).all()
    codes = {row.kind: row.token for row in rows}
    missing = [kind for kind in WORK_CODE_KINDS if kind not in codes]
    for kind in missing:
        codes[kind] = secrets.token_urlsafe(WORK_CODE_TOKEN_BYTES)
        db.add(WorkCode(user_id=user.id, kind=kind, token=codes[kind]))
    if missing:
        await db.commit()
    return codes


async def reset_codes(db: AsyncSession, user: User) -> dict[str, str]:
    await db.execute(delete(WorkCode).where(WorkCode.user_id == user.id))
    await db.commit()
    return await codes_of(db, user)


async def open_shift(db: AsyncSession, user_id: int) -> WorkShift | None:
    return await db.scalar(select(WorkShift).where(WorkShift.user_id == user_id, WorkShift.end.is_(None)))


async def scan(db: AsyncSession, user: User, token: str) -> ScanOutcome:
    code = await db.scalar(select(WorkCode).where(WorkCode.token == token))
    if code is None:
        raise HTTPException(404, "Unknown code")
    if code.user_id != user.id:
        raise HTTPException(403, "This code belongs to someone else")
    current = await open_shift(db, user.id)
    if code.kind == WORK_CODE_IN:
        if current is not None:
            return ScanOutcome(WORK_SCAN_ALREADY_IN, current)
        shift = WorkShift(user_id=user.id, start=utcnow())
        db.add(shift)
        await db.commit()
        await db.refresh(shift)
        return ScanOutcome(WORK_SCAN_IN, shift)
    if code.kind == WORK_CODE_OUT and current is not None:
        current.end = max(utcnow(), as_utc(current.start))
        await db.commit()
        await db.refresh(current)
        return ScanOutcome(WORK_SCAN_OUT, current)
    return ScanOutcome(WORK_SCAN_NOT_IN, None)


def check_range(start: datetime, end: datetime) -> None:
    if end <= start:
        raise HTTPException(422, "End must be after start")
    if (end - start).days > WORK_RANGE_MAX_DAYS:
        raise HTTPException(422, f"At most {WORK_RANGE_MAX_DAYS} days at once")


async def shifts_between(db: AsyncSession, start: datetime, end: datetime) -> list[WorkShift]:
    query = (
        select(WorkShift)
        .where(WorkShift.start < end, or_(WorkShift.end.is_(None), WorkShift.end > start))
        .order_by(WorkShift.start)
    )
    return list((await db.scalars(query)).all())


async def open_shifts(db: AsyncSession) -> list[WorkShift]:
    return list((await db.scalars(select(WorkShift).where(WorkShift.end.is_(None)).order_by(WorkShift.start))).all())


async def own_shift(db: AsyncSession, user: User, shift_id: int) -> WorkShift:
    shift = await db.get(WorkShift, shift_id)
    if shift is None or shift.user_id != user.id:
        raise HTTPException(404, "Shift not found")
    return shift


async def check_times(db: AsyncSession, user: User, start: datetime, end: datetime | None, skip_id: int | None = None) -> None:
    if end is not None and as_utc(end) <= as_utc(start):
        raise HTTPException(422, "End must be after start")
    if as_utc(start) > utcnow():
        raise HTTPException(422, "Start cannot be in the future")
    until = end if end is not None else utcnow()
    query = select(WorkShift.id).where(
        WorkShift.user_id == user.id, WorkShift.start < until, or_(WorkShift.end.is_(None), WorkShift.end > start),
    )
    if skip_id is not None:
        query = query.where(WorkShift.id != skip_id)
    if await db.scalar(query.limit(1)) is not None:
        raise HTTPException(409, "Overlaps another shift")
