from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ...config import get_settings
from ...services import auth
from ...services.budget import BudgetGuard
from ...services.context import Ctx, get_ctx

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/healthz")
def healthz():
    return {"ok": True}


@router.get("/readyz")
def readyz(ctx: Ctx = Depends(get_ctx)):
    ctx.storage.healthcheck()
    return {"ok": True, "storage_mode": ctx.settings.storage_mode}


@router.get("/config")
def public_config(ctx: Ctx = Depends(get_ctx)):
    return {
        "storage_mode": ctx.settings.storage_mode,
        "access_code_required": bool(ctx.settings.api_token),
        "browser_runs_jobs": ctx.settings.browser_runs_jobs,
        "browser_parallel_jobs": ctx.cfg.jobs.browser_parallel_jobs,
        "models": ctx.cfg.models.model_dump(),
        "image": {"draft_quality": ctx.cfg.image.draft_quality, "final_quality": ctx.cfg.image.final_quality},
        "review": ctx.cfg.review.model_dump(),
        "agents": ctx.cfg.agents.model_dump(),
    }


@router.get("/budget")
def budget(ctx: Ctx = Depends(get_ctx)):
    return BudgetGuard(ctx.storage, ctx.cfg).status()


class SignupIn(BaseModel):
    email: str
    password: str = Field(max_length=auth.PASSWORD_MAX)
    confirm_password: str = Field(max_length=auth.PASSWORD_MAX)
    name: str = Field(default="", max_length=80)
    access_code: str = ""


class LoginIn(BaseModel):
    email: str
    password: str = Field(max_length=auth.PASSWORD_MAX)


def _cookie_args() -> dict:
    cross = get_settings().cookie_cross_site
    # Frontend and API on different domains need SameSite=None; Secure, or the browser drops the cookie.
    return {"httponly": True, "samesite": "none" if cross else "lax", "secure": cross}


def _fail(response: Response, err: auth.AuthError) -> dict:
    response.status_code = err.status
    if err.retry_after:
        response.headers["Retry-After"] = str(err.retry_after)
    return {"error": {"code": err.code, "message": err.message}}


def _signed_in(response: Response, ctx: Ctx, user: dict) -> dict:
    """Start a session: HttpOnly cookie + the same token for the Authorization header."""
    settings = get_settings()
    email = user["email"]
    claimed = ctx.storage.claim_unowned_projects(email)   # projects made before sign-in existed
    token = auth.issue(settings, email)
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, **_cookie_args())
    response.headers["Cache-Control"] = "no-store"
    return {"user": {"email": email, "name": user.get("name", "")}, "token": token,
            "media_token": auth.issue_media(settings, email), "claimed_projects": claimed}


@router.post("/auth/signup", status_code=201)
def signup(body: SignupIn, response: Response, ctx: Ctx = Depends(get_ctx)):
    """First time: email + password + confirm password. Also sets the first password of older accounts."""
    settings = get_settings()
    try:
        email = auth.normalize_email(body.email)
        if settings.api_token and not hmac.compare_digest(body.access_code.encode(), settings.api_token.encode()):
            raise auth.AuthError(401, "bad_access_code", "That team access code is not right.")
        auth.check_new_password(body.password, body.confirm_password)
        user = ctx.storage.create_account(email, body.name.strip(), auth.hash_password(body.password))
        if user is None:
            raise auth.AuthError(409, "account_exists", "This email already has an account. Sign in instead.")
    except auth.AuthError as err:
        return _fail(response, err)
    return _signed_in(response, ctx, user)


@router.post("/auth/login")
def login(body: LoginIn, response: Response, ctx: Ctx = Depends(get_ctx)):
    """Every time after: email + password."""
    try:
        email = auth.normalize_email(body.email)
        auth.check_locked(ctx.storage, email)
        creds = ctx.storage.get_credentials(email)
        if creds and not creds["password_hash"]:
            raise auth.AuthError(409, "password_not_set",
                                 "This account has no password yet. Create one to continue.")
        if not auth.verify_password(creds["password_hash"] if creds else None, body.password):
            auth.record_failure(ctx.storage, email)
            raise auth.AuthError(401, "bad_credentials", "Email or password is incorrect.")
    except auth.AuthError as err:
        return _fail(response, err)
    auth.clear_failures(ctx.storage, email)
    if auth.needs_rehash(creds["password_hash"]):
        ctx.storage.set_password_hash(email, auth.hash_password(body.password))
    user = ctx.storage.upsert_user(email)   # refresh last sign-in
    return _signed_in(response, ctx, user)


@router.get("/auth/me")
def me(request: Request, response: Response, ctx: Ctx = Depends(get_ctx)):
    email = getattr(request.state, "user_email", None)
    if not email:
        response.status_code = 401
        return {"error": {"code": "signed_out", "message": "Please sign in."}}
    user = ctx.storage.get_user(email)
    if user is None:   # account deleted: the token no longer means anything
        response.status_code = 401
        return {"error": {"code": "signed_out", "message": "Please sign in."}}
    response.headers["Cache-Control"] = "no-store"
    return {"user": {"email": user["email"], "name": user.get("name", "")},
            "media_token": auth.issue_media(get_settings(), email)}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE, **{k: v for k, v in _cookie_args().items() if k != "httponly"})
    return {"ok": True}
