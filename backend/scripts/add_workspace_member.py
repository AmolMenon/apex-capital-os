"""Operator tool (M12): put a user in a team workspace, so that colleagues share deals.

Self-registration gives every new user a private workspace. There is no API to join another one (deliberately: who
may see a firm's deals is an operator decision). This tool:

1. adds the user to the team workspace, named by its id or by the email of a user already in it;
2. by default, leaves the user's other workspaces **if they hold no deals**. These are normally the private workspace
   created at registration. The web app assumes one workspace per user and would otherwise ask which one to use.

A workspace that holds deals is never left: the tool lists it and stops. No deal, document or workspace is deleted;
only membership rows change.

    python scripts/add_workspace_member.py new.analyst@fund.example --workspace-of partner@fund.example
    python scripts/add_workspace_member.py new.analyst@fund.example --workspace-id 3 --keep-other-workspaces

Global roles (Analyst, Partner, Admin, ...) are set separately with scripts/set_user_role.py.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run(db, email: str, *, workspace_id: int | None = None, workspace_of: str | None = None,
        keep_other: bool = False) -> tuple[int, list[str]]:
    """Returns (exit code, messages). Commits only on success."""
    import db.models as m

    msgs: list[str] = []
    user = db.query(m.User).filter(m.User.email == email).first()
    if user is None:
        return 1, [f"no user with email {email}"]
    if workspace_of:
        owner = db.query(m.User).filter(m.User.email == workspace_of).first()
        if owner is None:
            return 1, [f"no user with email {workspace_of}"]
        ws_ids = [w for (w,) in db.query(m.WorkspaceMembership.workspace_id).filter_by(user_id=owner.id)]
        if len(ws_ids) != 1:
            return 2, [f"{workspace_of} belongs to {len(ws_ids)} workspaces; name one with --workspace-id"]
        workspace_id = ws_ids[0]
    ws = db.get(m.Workspace, workspace_id) if workspace_id is not None else None
    if ws is None:
        return 1, [f"no workspace {workspace_id}"]

    mine = db.query(m.WorkspaceMembership).filter_by(user_id=user.id).all()
    if any(mb.workspace_id == ws.id for mb in mine):
        msgs.append(f"{email} is already a member of workspace {ws.id} ({ws.name})")
    else:
        db.add(m.WorkspaceMembership(workspace_id=ws.id, user_id=user.id, role="Member"))
        msgs.append(f"{email} added to workspace {ws.id} ({ws.name})")
    if not keep_other:
        for mb in mine:
            if mb.workspace_id == ws.id:
                continue
            deals = db.query(m.Decision).filter_by(workspace_id=mb.workspace_id).count()
            if deals:
                db.rollback()
                return 3, [f"workspace {mb.workspace_id} holds {deals} deal(s); nothing changed. Move or archive "
                           "them first, or use --keep-other-workspaces"]
            db.delete(mb)
            msgs.append(f"{email} left workspace {mb.workspace_id} (no deals)")
    db.commit()
    return 0, msgs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("email")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--workspace-id", type=int)
    g.add_argument("--workspace-of", help="email of a user who is already in the team workspace")
    ap.add_argument("--keep-other-workspaces", action="store_true")
    a = ap.parse_args(argv)
    from db.database import SessionLocal

    db = SessionLocal()
    try:
        code, msgs = run(db, a.email, workspace_id=a.workspace_id, workspace_of=a.workspace_of,
                         keep_other=a.keep_other_workspaces)
    finally:
        db.close()
    print("\n".join(msgs))
    return code


if __name__ == "__main__":
    sys.exit(main())
