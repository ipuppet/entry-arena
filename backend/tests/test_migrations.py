"""Smoke test for the single PostgreSQL baseline migration."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from flask_migrate import downgrade, upgrade
from sqlalchemy import inspect

from app import create_app
from app.extensions import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def test_baseline_upgrade_matches_models_and_downgrades(test_database_url):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": test_database_url,
        }
    )
    with app.app_context():
        db.session.remove()
        db.drop_all()
        with db.engine.begin() as conn:
            conn.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))

        upgrade(directory=str(MIGRATIONS_DIR), revision="head")
        inspector = inspect(db.engine)
        model_tables = set(db.metadata.tables)
        assert model_tables <= set(inspector.get_table_names())
        for table in db.metadata.sorted_tables:
            model_columns = {column.name: column for column in table.columns}
            db_columns = {column["name"]: column for column in inspector.get_columns(table.name)}
            assert set(model_columns) == set(db_columns), table.name
            for name, column in model_columns.items():
                assert bool(db_columns[name]["nullable"]) == bool(column.nullable), (
                    f"{table.name}.{name} nullable mismatch"
                )
        for table in db.metadata.sorted_tables:
            db_indexes = {index["name"] for index in inspector.get_indexes(table.name)}
            assert {index.name for index in table.indexes} <= db_indexes, table.name

        downgrade(directory=str(MIGRATIONS_DIR), revision="base")
        remaining = set(inspect(db.engine).get_table_names())
        assert not (model_tables & remaining)
