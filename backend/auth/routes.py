from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from typing import Any
from pydantic import BaseModel, ConfigDict

from db.database import get_db
from db.models import RoleEnum, User
from auth.jwt_handler import (
    verify_password,
    get_password_hash,
    create_access_token,
    create_refresh_token,
    credentials_exception,
    decode_refresh_token,
)
from auth.dependencies import get_current_active_user

router = APIRouter()

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"

class UserCreate(BaseModel):
    # Note: no `role` field. Self-registration can never choose a privileged
    # role (SYSTEM_AUDIT S2); unknown fields such as "role" are ignored.
    email: str
    password: str
    name: str


class RefreshRequest(BaseModel):
    refresh_token: str


# Role granted to self-registered users. Global elevated roles (e.g. Admin) are
# assigned by an operator: `python scripts/set_user_role.py <email> <role>`.
SELF_REGISTERED_ROLE = RoleEnum.ANALYST.value

class UserResponse(BaseModel):
    id: int
    email: str
    name: str
    role: str

    model_config = ConfigDict(from_attributes=True)

@router.post("/login", response_model=TokenResponse)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)) -> Any:
    """
    OAuth2 compatible token login, get an access token for future requests
    """
    user = db.query(User).filter(User.email == form_data.username).first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")

    return _issue_tokens(user)


def _issue_tokens(user: User) -> dict:
    claims = {"sub": str(user.id), "role": user.role}
    return {
        "access_token": create_access_token(data=claims),
        "refresh_token": create_refresh_token(data=claims),
        "token_type": "bearer",
    }


@router.post("/refresh", response_model=TokenResponse)
def refresh_tokens(body: RefreshRequest, db: Session = Depends(get_db)) -> Any:
    """Exchange a valid refresh token for a new access/refresh token pair."""
    token_data = decode_refresh_token(body.refresh_token)
    user = db.query(User).filter(User.id == int(token_data.user_id)).first()
    if not user or not user.is_active:
        raise credentials_exception()
    return _issue_tokens(user)

@router.post("/register", response_model=UserResponse)
def register(user_in: UserCreate, db: Session = Depends(get_db)) -> Any:
    """
    Create new user. (In production, this would be admin-only or invite-only)
    """
    user = db.query(User).filter(User.email == user_in.email).first()
    if user:
        raise HTTPException(
            status_code=400,
            detail="The user with this email already exists in the system.",
        )
    
    new_user = User(
        email=user_in.email,
        hashed_password=get_password_hash(user_in.password),
        name=user_in.name,
        role=SELF_REGISTERED_ROLE,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    # Create default workspace for the user
    from db.models import Workspace, WorkspaceMembership
    default_workspace = Workspace(name=f"{new_user.name}'s Workspace")
    db.add(default_workspace)
    db.commit()
    db.refresh(default_workspace)
    
    membership = WorkspaceMembership(
        workspace_id=default_workspace.id,
        user_id=new_user.id,
        role="Admin"
    )
    db.add(membership)
    db.commit()
    
    return new_user

@router.get("/me", response_model=UserResponse)
def read_users_me(current_user: User = Depends(get_current_active_user)) -> Any:
    """
    Get current user.
    """
    return current_user
