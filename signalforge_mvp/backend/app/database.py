from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import StaticPool

from app.config import config

DATABASE_URL = config.DATABASE_URL

if DATABASE_URL.startswith("sqlite:///:memory:"):
    engine = create_engine(
        DATABASE_URL,
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    engine = create_engine(DATABASE_URL, future=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# For sessions kept open across background cycles (the discovery registry): in
# autocommit mode a read never leaves the connection "idle in transaction",
# holding table locks until the next write happens to commit.
BackgroundSession = sessionmaker(
    autoflush=False, bind=engine.execution_options(isolation_level="AUTOCOMMIT")
)
Base = declarative_base()


def init_db():
    """Create all tables directly (legacy; prefer Alembic migrations)."""
    Base.metadata.create_all(bind=engine)
