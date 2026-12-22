from sqlalchemy.engine import Engine
from sqlalchemy import inspect, text
from sqlmodel import Session, create_engine, select

from app import crud
from app.core.config import settings
from app.models import User, UserCreate


def _create_db_engine() -> Engine:
    db_url = str(settings.SQLALCHEMY_DATABASE_URI)
    if settings.ENVIRONMENT != "local":
        return create_engine(db_url)
    try:
        eng = create_engine(db_url)
        with eng.connect():
            pass
        return eng
    except Exception:
        # Fallback to local SQLite database if PostgreSQL server is unreachable
        return create_engine(
            "sqlite:///./local_apivault.db",
            connect_args={"check_same_thread": False},
        )


engine = _create_db_engine()


# make sure all SQLModel models are imported (app.models) before initializing DB
# otherwise, SQLModel might fail to initialize relationships properly


def init_db(session: Session) -> None:
    from sqlmodel import SQLModel

    import app.models  # noqa

    # Create tables in PostgreSQL if they do not exist yet
    SQLModel.metadata.create_all(engine)

    if engine.dialect.name == "sqlite":
        inspector = inspect(engine)
        if "apidocument" in inspector.get_table_names():
            columns = {column["name"] for column in inspector.get_columns("apidocument")}
            if "content" not in columns:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            "ALTER TABLE apidocument "
                            "ADD COLUMN content TEXT NOT NULL DEFAULT ''"
                        )
                    )

    user = session.exec(
        select(User).where(User.email == settings.FIRST_SUPERUSER)
    ).first()
    if not user:
        user_in = UserCreate(
            email=settings.FIRST_SUPERUSER,
            password=settings.FIRST_SUPERUSER_PASSWORD,
            is_superuser=True,
        )
        user = crud.create_user(session=session, user_create=user_in)
