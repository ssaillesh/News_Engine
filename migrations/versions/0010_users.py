"""users: accounts, and an owner on every watchlist item and holding

Existing watchlist and holdings rows are kept with ``user_id`` NULL. They stay the
single-user (no sign-in) portfolio until ``archiver claim-portfolio EMAIL``
assigns them to an account.

The watchlist's primary key was the ticker alone, which cannot hold the same
ticker for two people, so the table is rebuilt with a surrogate ``id`` and a
unique (user_id, ticker) pair. Rebuilding (rather than altering the key in
place) works the same on SQLite and Postgres.

Revision ID: 0010_users
Revises: 0009_universe
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_users"
down_revision: str | None = "0009_universe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    _drop_stray_users_table()
    op.create_table(
        "users",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("last_login_at", _TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    # ── watchlist: rebuild with an owner ─────────────────────────────────────
    op.create_table(
        "_watchlist_0010",
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("added_at", _TS, nullable=False),
    )
    op.execute(
        "INSERT INTO _watchlist_0010 (ticker, note, added_at) "
        "SELECT ticker, note, added_at FROM watchlist"
    )
    op.drop_table("watchlist")
    op.create_table(
        "watchlist",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("user_id", _ID, nullable=True),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("added_at", _TS, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_watchlist"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_watchlist_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("user_id", "ticker", name="uq_watchlist_user_ticker"),
    )
    op.create_index("ix_watchlist_ticker", "watchlist", ["ticker"])
    op.execute(
        "INSERT INTO watchlist (ticker, note, added_at) "
        "SELECT ticker, note, added_at FROM _watchlist_0010"
    )
    op.drop_table("_watchlist_0010")

    # ── holdings: add an owner ───────────────────────────────────────────────
    with op.batch_alter_table("holdings") as batch:
        batch.add_column(sa.Column("user_id", _ID, nullable=True))
        batch.create_foreign_key(
            "fk_holdings_user_id_users", "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_holdings_user_id", ["user_id"])


def _drop_stray_users_table() -> None:
    """Older CLI commands created any missing table from the live models at
    startup, so a machine running the new code against a database still at 0009
    can have made an empty ``users`` table before this revision ran. Drop it so
    the table is created here as specified. One with accounts in it is not ours
    to drop: stop and say so."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("users"):
        return
    if bind.execute(sa.text("SELECT COUNT(*) FROM users")).scalar():
        raise RuntimeError(
            "a 'users' table with rows already exists; revision 0010_users would replace it"
        )
    op.drop_table("users")


def downgrade() -> None:
    # Collapses everyone's watchlists into one (duplicates by ticker keep the
    # earliest) and drops all accounts. Holdings keep their lots, unowned.
    with op.batch_alter_table("holdings") as batch:
        batch.drop_index("ix_holdings_user_id")
        batch.drop_constraint("fk_holdings_user_id_users", type_="foreignkey")
        batch.drop_column("user_id")

    op.create_table(
        "_watchlist_0010",
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("added_at", _TS, nullable=False),
    )
    op.execute(
        "INSERT INTO _watchlist_0010 (ticker, note, added_at) "
        "SELECT ticker, MIN(note), MIN(added_at) FROM watchlist GROUP BY ticker"
    )
    op.drop_index("ix_watchlist_ticker", table_name="watchlist")
    op.drop_table("watchlist")
    op.create_table(
        "watchlist",
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("added_at", _TS, nullable=False),
        sa.PrimaryKeyConstraint("ticker", name="pk_watchlist"),
    )
    op.execute(
        "INSERT INTO watchlist (ticker, note, added_at) "
        "SELECT ticker, note, added_at FROM _watchlist_0010"
    )
    op.drop_table("_watchlist_0010")
    op.drop_table("users")
