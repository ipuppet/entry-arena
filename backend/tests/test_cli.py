"""CLI bootstrap commands."""

from __future__ import annotations

from sqlalchemy import select

from app.extensions import db
from app.models.bank import QuestionBank
from app.models.user import User


def test_seed_demo_and_create_admin(app):
    runner = app.test_cli_runner()
    first = runner.invoke(
        args=["seed-demo", "--admin-password", "adminpass123", "--questions", "2"]
    )
    assert first.exit_code == 0, first.output
    second = runner.invoke(args=["seed-demo", "--admin-password", "adminpass123"])
    assert second.exit_code == 0, second.output
    assert "already exists, skipping" in second.output

    created = runner.invoke(
        args=["create-admin", "--username", "admin2", "--password", "adminpass123"]
    )
    assert created.exit_code == 0, created.output

    with app.app_context():
        admin = db.session.scalar(select(User).where(User.username == "admin"))
        assert admin.role == "admin"
        assert db.session.scalar(select(User).where(User.username == "admin2")) is not None
        banks = db.session.scalars(select(QuestionBank)).all()
        assert len(banks) == 1
        assert [column["header"] for column in banks[0].columns] == [
            "身份证号",
            "账号",
            "金额",
        ]
        assert len(banks[0].questions) == 2
        assert banks[0].is_competition_set is True
