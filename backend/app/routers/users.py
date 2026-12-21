from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from ..database import get_session
from ..models.user import User, UserPublic, UserCreate, UserUpdateSelf, UserUpdateAdmin
from ..services.auth import hash_password, verify_password, get_current_user, require_admin
from ..services.permissions import GRANTABLE

router = APIRouter(prefix="/api/users", tags=["users"])


def _grants_text(grants: list[str]) -> str:
    unknown = sorted(set(grants) - set(GRANTABLE))
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown permission: {', '.join(unknown)}")
    return ",".join(sorted(set(grants)))


@router.get("/grantable")
def grantable(_: User = Depends(get_current_user)):
    """Areas an admin can switch on for an operator. Used by the Users page."""
    return [{"key": k, "label": v} for k, v in GRANTABLE.items()]


@router.get("/", response_model=list[UserPublic])
def list_users(_: User = Depends(require_admin), session: Session = Depends(get_session)):
    return session.exec(select(User).order_by(User.username)).all()


@router.post("/", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
def create_user(
    data: UserCreate,
    _: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    if session.exec(select(User).where(User.username == data.username)).first():
        raise HTTPException(status_code=400, detail="Username already taken")
    user = User(
        username=data.username,
        hashed_password=hash_password(data.password),
        is_admin=data.is_admin,
        # Admins have everything, so access settings are only kept for everyone else
        read_only=data.read_only and not data.is_admin,
        grants="" if data.is_admin else _grants_text(data.grants),
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserPublic)
def update_user(
    user_id: int,
    data: UserUpdateAdmin,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    target = session.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Non-admins can only edit themselves, and cannot change their own access
    if not current_user.is_admin:
        if current_user.id != user_id:
            raise HTTPException(status_code=403, detail="Cannot edit another user's account")
        if data.is_admin is not None:
            raise HTTPException(status_code=403, detail="Cannot change admin status")
        if data.read_only is not None or data.grants is not None:
            raise HTTPException(status_code=403, detail="Only an admin can change access")

    if data.username is not None:
        existing = session.exec(select(User).where(User.username == data.username)).first()
        if existing and existing.id != user_id:
            raise HTTPException(status_code=400, detail="Username already taken")
        target.username = data.username

    if data.password is not None:
        # Your own password: prove you know the current one (a stolen session can't lock you out).
        # SSO accounts have none yet, so they can set a first one.
        if target.id == current_user.id and target.hashed_password:
            try:
                ok = verify_password((data.current_password or "").strip(), target.hashed_password)
            except ValueError:
                ok = False
            if not ok:
                raise HTTPException(status_code=403, detail="Current password is incorrect")
        target.hashed_password = hash_password(data.password)
        target.token_version = (target.token_version or 0) + 1   # sign out every existing session

    if current_user.is_admin and data.is_admin is not None:
        # Prevent an admin from removing their own admin status
        if target.id == current_user.id and not data.is_admin:
            raise HTTPException(status_code=400, detail="Cannot remove your own admin status")
        target.is_admin = data.is_admin

    if current_user.is_admin:
        if data.grants is not None:
            target.grants = _grants_text(data.grants)
        if data.read_only is not None:
            target.read_only = data.read_only
        if target.is_admin:
            target.read_only, target.grants = False, ""   # admins have everything; drop the restrictions

    session.add(target)
    session.commit()
    session.refresh(target)
    return target


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: int,
    current_user: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    if current_user.id == user_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    target = session.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    session.delete(target)
    session.commit()
