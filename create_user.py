"""Create a local HOD or faculty account. Run: python create_user.py"""

import getpass
import auth


def main():
    username = input("Username: ").strip()
    role = input("Role (hod/faculty): ").strip().lower()
    entities = []
    roles = []
    if role == "faculty":
        raw = input("Allowed entity names, separated by commas: ")
        entities = [item.strip() for item in raw.split(",") if item.strip()]
        if not entities:
            raise SystemExit("Faculty accounts need at least one assigned entity.")
        raw_roles = input(
            f"Coordinator roles ({', '.join(auth.COORDINATOR_ROLES)}) [optional]: "
        )
        roles = [item.strip().lower() for item in raw_roles.split(",") if item.strip()]
    password = getpass.getpass("Password (at least 12 characters): ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("Passwords did not match.")
    auth.create_user(username, password, role, entities, roles=roles)
    print(f"Created {role} account '{username}'.")


if __name__ == "__main__":
    main()
