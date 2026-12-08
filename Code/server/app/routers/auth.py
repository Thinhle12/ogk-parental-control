from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Parent
from app.schemas.auth import Credentials
from app.security import sessions
from app.security.rbac import client_ip, require_parent
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

SESSION_MAX_AGE = int(sessions.SESSION_TTL.total_seconds())


@router.post("/register", status_code=201)
def register(body: Credentials, request: Request, db: Session = Depends(get_db)):
    request.app.state.register_limiter.check(client_ip(request) or "unknown")
    parent = auth_service.register(db, body.email, body.password, request.app.state.settings.admin_emails)
    return {"id": parent.id, "email": parent.email}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    request.app.state.login_limiter.check(client_ip(request) or "unknown")
    parent, token, csrf = auth_service.login(db, body.email, body.password, client_ip(request))
    secure = request.app.state.settings.cookie_secure
    response.set_cookie("session", token, max_age=SESSION_MAX_AGE, httponly=True, secure=secure, samesite="lax", path="/")
    response.set_cookie("csrf_token", csrf, max_age=SESSION_MAX_AGE, httponly=False, secure=secure, samesite="lax", path="/")
    return {"parent_id": parent.id}


@router.post("/logout", status_code=204)
def logout(request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)):
    sessions.revoke_session(db, request.cookies["session"])
    response = Response(status_code=204)
    response.delete_cookie("session", path="/")
    response.delete_cookie("csrf_token", path="/")
    return response
