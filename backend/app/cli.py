"""Flask CLI commands: database bootstrap helpers, admin creation, demo data."""

from __future__ import annotations

import secrets

import click
from sqlalchemy import select

from app.extensions import db
from app.models.bank import Question, QuestionBank
from app.models.user import User
from app.utils import USERNAME_RE, clean_text, utcnow
from app.errors import ApiError

DEMO_COLUMNS = [
    {"key": "id_number", "header": "身份证号"},
    {"key": "account_number", "header": "账号"},
    {"key": "amount", "header": "金额"},
]

# Each demo row has three values matching DEMO_COLUMNS; strings keep leading zeros.
DEMO_QUESTIONS = [
    ("11010119900307651X", "6222020200001234567", "1250.00"),
    ("310101198812120028", "6228480012345678901", "880.50"),
    ("44030119950618001x", "0001234567890123456", "10000"),
    ("510101197803210413", "6217003456789012345", "66.80"),
    ("320102199101019876", "6225880123456789", "0.99"),
    ("001234567890123456", "6230521678901234567", "1200.00"),
    ("370202198911230024", "6212260011223344556", "300"),
    ("420106199205061350", "6226098765432109876", "45.60"),
    ("610103198704172211", "6227001234567890123", "500.25"),
    ("150102199312310012", "6217990000111122223", "98.70"),
]


def register_cli(app) -> None:
    @app.cli.command("create-admin")
    @click.option("--username", required=True, help="Login name (3-32 characters)")
    @click.option("--password", default=None, help="Password; prompted if omitted")
    @click.option("--nickname", default=None, help="Display name (defaults to username)")
    @click.option("--branch", default="总行", help="Branch name")
    def create_admin(username, password, nickname, branch):
        """Create an administrator account (no password is stored in code)."""
        username = (username or "").strip().lower()
        if not USERNAME_RE.fullmatch(username):
            raise click.ClickException(
                "Username must be 3-32 characters: letters, digits, underscore, dot or hyphen"
            )
        if db.session.scalar(select(User).where(User.username == username)):
            raise click.ClickException(f"Username {username} already exists")
        if password is None:
            password = click.prompt("Admin password", hide_input=True, confirmation_prompt=True)
        if len(password) < app.config["PASSWORD_MIN_LENGTH"]:
            raise click.ClickException(
                f"Password must be at least {app.config['PASSWORD_MIN_LENGTH']} characters"
            )
        try:
            nickname = clean_text(nickname or username, "nickname", 1, 32)
            branch = clean_text(branch, "branch", 1, 64)
        except ApiError as err:
            raise click.ClickException(err.message)
        user = User(
            username=username, nickname=nickname, branch=branch, role="admin", is_active=True
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Admin created: {username} (uuid={user.uuid})")

    @app.cli.command("seed-demo")
    @click.option("--admin-username", default="admin", show_default=True)
    @click.option(
        "--admin-password",
        default=None,
        help="Used to create an admin when none exists; prompted if omitted",
    )
    @click.option("--questions", type=int, default=len(DEMO_QUESTIONS), show_default=True)
    def seed_demo(admin_username, admin_password, questions):
        """Create a sample approved competition-set bank so a fresh install can be tried."""
        admin = db.session.scalar(
            select(User).where(User.role == "admin", User.is_active.is_(True)).limit(1)
        )
        if admin is None:
            if admin_password is None:
                admin_password = click.prompt(
                    "Admin password", hide_input=True, confirmation_prompt=True
                )
            if len(admin_password) < app.config["PASSWORD_MIN_LENGTH"]:
                raise click.ClickException("Admin password is too short")
            admin_username = (admin_username or "").strip().lower()
            if not USERNAME_RE.fullmatch(admin_username):
                raise click.ClickException(
                    "Username must be 3-32 characters: letters, digits, underscore, dot or hyphen"
                )
            admin = User(
                username=admin_username,
                nickname="管理员",
                branch="总行",
                role="admin",
                is_active=True,
            )
            admin.set_password(admin_password)
            db.session.add(admin)
            db.session.flush()
            click.echo(f"Admin created: {admin_username}")

        existing = db.session.scalar(
            select(QuestionBank).where(QuestionBank.name == "业务录入基础练习")
        )
        if existing:
            click.echo("Sample bank already exists, skipping")
            return

        count = max(1, min(questions, 200))
        rows = [DEMO_QUESTIONS[i % len(DEMO_QUESTIONS)] for i in range(count)]
        bank = QuestionBank(
            name="业务录入基础练习",
            description="内置示例题库：三列（身份证号、账号、金额），题库也可以自定义列。",
            columns=[dict(column) for column in DEMO_COLUMNS],
            owner_id=admin.id,
            status="approved",
            visibility="public",
            is_competition_set=True,
            reviewed_by=admin.id,
            reviewed_at=utcnow(),
        )
        db.session.add(bank)
        db.session.flush()
        for seq, row in enumerate(rows, start=1):
            db.session.add(
                Question(
                    bank_id=bank.id,
                    seq=seq,
                    values=list(row),
                )
            )
        db.session.commit()
        click.echo(
            f"Sample bank created: uuid={bank.uuid}, questions={count}, "
            "set as the competition set"
        )

    @app.cli.command("seed-demo-user")
    @click.option("--username", default="demo", show_default=True)
    def seed_demo_user(username):
        """Create a regular demo account with a random printed password."""
        username = (username or "").strip().lower()
        if not USERNAME_RE.fullmatch(username):
            raise click.ClickException(
                "Username must be 3-32 characters: letters, digits, underscore, dot or hyphen"
            )
        if db.session.scalar(select(User).where(User.username == username)):
            raise click.ClickException(f"Username {username} already exists")
        password = secrets.token_urlsafe(12)
        user = User(username=username, nickname="演示用户", branch="示例支行", role="user")
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(
            f"Demo user created: {username} / {password} "
            "(change the password after signing in via Profile)"
        )
