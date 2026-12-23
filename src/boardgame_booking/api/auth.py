"""注册、登录、退出和当前用户。"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from boardgame_booking.config.security import (
    is_admin_username,
    registration_allowed,
)
from boardgame_booking.services.auth_service import AuthService, AuthValidationError, DuplicateUsernameError

router = APIRouter(prefix="/api/auth", tags=["认证"])


class RegisterBody(BaseModel):
    username: str
    password: str
    display_name: str


class LoginBody(BaseModel):
    username: str
    password: str


def require_login(request: Request) -> dict:
    user = AuthService().current_user(request.session)
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def require_admin(request: Request) -> dict:
    """管理员白名单守卫：未登录 401，已登录但不在 `ADMIN_USERNAMES` 里 403。

    未配置白名单时集合为空，默认拒绝所有管理面访问（本地开发需在 `.env` 填自己的用户名）。
    """
    user = require_login(request)
    if not is_admin_username(user.get("username")):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


@router.post("/register")
async def register(body: RegisterBody, request: Request):
    if not registration_allowed():
        raise HTTPException(status_code=403, detail="当前未开放注册")
    try:
        user = AuthService().register(body.username, body.password, body.display_name)
    except DuplicateUsernameError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuthValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    request.session["user_id"] = str(user["id"])
    return {"username": user["username"], "display_name": user["display_name"]}


@router.post("/login")
async def login(body: LoginBody, request: Request):
    user = AuthService().login(body.username, body.password, request.session)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    return {"username": user["username"], "display_name": user["display_name"]}


@router.post("/logout")
async def logout(request: Request):
    AuthService().logout(request.session)
    return {"authenticated": False}


@router.get("/me")
async def me(request: Request):
    user = AuthService().current_user(request.session)
    if not user:
        return {"authenticated": False}
    return {
        "authenticated": True,
        "username": user["username"],
        "display_name": user["display_name"],
        "is_admin": is_admin_username(user.get("username")),
    }
