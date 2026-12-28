from fastapi import HTTPException
from starlette.requests import HTTPConnection

from app.db.base import SessionLocal
from app.models import User
from app.services.auth.cookie import read_jwt
from app.services.auth.default import auth_service
from app.services.auth.service import InvalidToken
from app.services.users.default import user_service


async def signed_in_user(request: HTTPConnection) -> User:
    token = read_jwt(request.headers.get("cookie"))
    if token is None:
        raise HTTPException(401, "Sign in required")
    try:
        subject = auth_service.validate_token(token)
    except InvalidToken as exc:
        raise HTTPException(401, "Session expired") from exc
    async with SessionLocal() as db:
        user = await user_service.get_by_subject(db, subject)
    if user is None:
        raise HTTPException(401, "Sign in required")
    return user
