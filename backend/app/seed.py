"""Creates the tables and, if the database is empty, loads the demo brand and demo logins.

Run by hand:  python -m app.seed            (keeps existing data)
              python -m app.seed --reset    (deletes everything first)
"""
import csv
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from .brand import add_sample_numbers, load_catalog, set_setting
from .config import BACKEND_DIR, DEMO_AGENT_OPERATOR_KEY, DEMO_AGENT_VIEWER_KEY, DEMO_PASSWORD
from .db import SessionLocal
from .models import Agent, Product, User
from .schemas import ProductIn
from .security import hash_key, hash_password

CATALOG = BACKEND_DIR / "data" / "blackberrys_catalog.csv"
DEMO_USERS = [("Asha Admin", "admin@invex.demo", "admin"), ("Manav Manager", "manager@invex.demo", "manager"),
              ("Anil Analyst", "analyst@invex.demo", "analyst")]


def migrate(reset: bool = False) -> None:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    if reset:
        command.downgrade(config, "base")
    command.upgrade(config, "head")


def seed() -> None:
    with SessionLocal() as db:
        if not db.scalar(select(func.count(User.id))):
            for name, email, role in DEMO_USERS:
                db.add(User(name=name, email=email, role=role, password_hash=hash_password(DEMO_PASSWORD)))
            for name, key, role in (("Demo viewer agent", DEMO_AGENT_VIEWER_KEY, "agent_viewer"),
                                    ("Demo operator agent", DEMO_AGENT_OPERATOR_KEY, "agent_operator")):
                db.add(Agent(name=name, role=role, key_hash=hash_key(key), key_hint=f"{key[:10]}…{key[-4:]}"))
            if not db.scalar(select(func.count(Product.id))):
                with CATALOG.open(encoding="utf-8") as file:
                    load_catalog(db, [ProductIn(**row) for row in csv.DictReader(file)], replace=False)
                set_setting(db, "brand_name", "Blackberrys")
                set_setting(db, "brand_url", "https://blackberrys.com")
                add_sample_numbers(db)
            db.commit()


if __name__ == "__main__":
    migrate(reset="--reset" in sys.argv)
    seed()
    print("Database ready.")
