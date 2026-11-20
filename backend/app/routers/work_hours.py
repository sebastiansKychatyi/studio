from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from .. import work_hours
from ..constants import WORK_CODE_IN, WORK_CODE_OUT
from ..db import get_db
from ..models import User, WorkShift
from ..schemas import WorkCodesOut, WorkScanIn, WorkScanOut, WorkShiftIn, WorkShiftOut, WorkShiftPatch, WorkShiftsOut
from ..security import cookie_session_user, current_user

router = APIRouter(prefix="/work", tags=["work hours"])


def _codes_out(codes: dict[str, str]) -> WorkCodesOut:
    return WorkCodesOut(code_in=codes[WORK_CODE_IN], code_out=codes[WORK_CODE_OUT])


@router.get("/codes", response_model=WorkCodesOut)
async def get_codes(user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    return _codes_out(await work_hours.codes_of(db, user))


@router.post("/codes/reset", response_model=WorkCodesOut)
async def reset_codes(user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    return _codes_out(await work_hours.reset_codes(db, user))


@router.post("/scan", response_model=WorkScanOut)
async def scan(body: WorkScanIn, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    outcome = await work_hours.scan(db, user, body.token)
    return WorkScanOut(result=outcome.result, shift=outcome.shift)


@router.get("/shifts", response_model=WorkShiftsOut)
async def list_shifts(
    start: datetime = Query(alias="from"), end: datetime = Query(alias="to"),
    _: User = Depends(current_user), db: AsyncSession = Depends(get_db),
):
    work_hours.check_range(start, end)
    return WorkShiftsOut(shifts=await work_hours.shifts_between(db, start, end), open=await work_hours.open_shifts(db))


@router.post("/shifts", response_model=WorkShiftOut, status_code=201)
async def add_shift(body: WorkShiftIn, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    await work_hours.check_times(db, user, body.start, body.end)
    shift = WorkShift(user_id=user.id, start=body.start, end=body.end, note=body.note.strip(), edited=True)
    db.add(shift)
    await db.commit()
    await db.refresh(shift)
    return shift


@router.patch("/shifts/{shift_id}", response_model=WorkShiftOut)
async def update_shift(shift_id: int, body: WorkShiftPatch, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    shift = await work_hours.own_shift(db, user, shift_id)
    start = body.start or shift.start
    end = body.end or shift.end
    if body.start is not None or body.end is not None:
        await work_hours.check_times(db, user, start, end, skip_id=shift.id)
        shift.start, shift.end, shift.edited = start, end, True
    if body.note is not None:
        shift.note = body.note.strip()
    await db.commit()
    await db.refresh(shift)
    return shift


@router.delete("/shifts/{shift_id}", status_code=204)
async def delete_shift(shift_id: int, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    await db.delete(await work_hours.own_shift(db, user, shift_id))
    await db.commit()
