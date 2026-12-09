from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.schemas import LoginRequest, TokenResponse
from app.security import create_access_token, verify_password


router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    # 按照用户名查用户
    user = db.scalar(
        select(User).where(User.username == payload.username)
    )
    # 校验用户不存在或者密码错误，统一返回防止攻击者枚举
    if user is None or not verify_password(
        payload.password,
        user.password_hash
    ):
        raise HTTPException(
            status_code=401,
            detail="用户名或者密码错误",
            headers={"WWW-Authenticate": "Bearer"}, # 401响应的HTTP规范
        )
    return TokenResponse(
        access_token=create_access_token(user.id) # 用security.py 签发 JWT
    )