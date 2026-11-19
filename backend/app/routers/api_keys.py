from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import API_KEYS_PER_USER
from ..db import get_db
from ..models import ApiKey, User
from ..schemas import ApiKeyCreatedOut, ApiKeyIn, ApiKeyOut
from ..security import cookie_session_user, issue_api_key

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.get("", response_model=list[ApiKeyOut])
async def list_api_keys(user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id.desc()))).all()


@router.post("", response_model=ApiKeyCreatedOut, status_code=201)
async def create_api_key(body: ApiKeyIn, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    if await db.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.user_id == user.id)) >= API_KEYS_PER_USER:
        raise HTTPException(400, f"At most {API_KEYS_PER_USER} API keys")
    issued = issue_api_key()
    key = ApiKey(user_id=user.id, name=body.name.strip(), scope=body.scope, token_hash=issued.token_hash, hint=issued.hint)
    db.add(key)
    await db.commit()
    await db.refresh(key)
    return ApiKeyCreatedOut(**ApiKeyOut.model_validate(key).model_dump(), token=issued.token)


@router.delete("/{key_id}", status_code=204)
async def delete_api_key(key_id: int, user: User = Depends(cookie_session_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(delete(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id))
    if not result.rowcount:
        raise HTTPException(404, "API key not found")
    await db.commit()
