"""
Operator tool: set a user's global role.

Self-registration always creates Analyst users (see auth/routes.py). Elevated
global roles such as Admin must be granted deliberately by an operator with
database access:

    python scripts/set_user_role.py someone@fund.com Admin
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import SessionLocal  # noqa: E402
from db.models import RoleEnum, User  # noqa: E402


def main(argv):
    if len(argv) != 3 or argv[2] not in {r.value for r in RoleEnum}:
        print(f"usage: {argv[0]} <email> <{'|'.join(r.value for r in RoleEnum)}>")
        return 2
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == argv[1]).first()
        if not user:
            print(f"no user with email {argv[1]}")
            return 1
        user.role = argv[2]
        db.commit()
        print(f"{user.email}: role set to {user.role}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
