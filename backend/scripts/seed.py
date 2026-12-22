"""Idempotent seed script for restaurants.json and dishes.json.

Preserves exact dataset IDs (R001..R120, D0001..D3000) and stores restaurant
descriptions only in description_raw (never exposed via API, MCP, or LLM).

Uses bulk upsert (ON CONFLICT DO UPDATE) for fast remote seeding on Neon Postgres
and local SQLite compatibility.

Usage (from backend/):
    python -m scripts.seed
"""

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db.models import Base, Dish, Restaurant
from app.db.session import get_engine, get_session_factory

logger = logging.getLogger(__name__)
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _bulk_upsert(
    db: Session,
    table: Any,
    rows: list[dict[str, Any]],
    index_col: str = "id",
) -> None:
    if not rows:
        return
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
    chunk_size = 500
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        stmt = insert_fn(table).values(chunk)
        update_cols = {
            c.name: stmt.excluded[c.name] for c in table.__table__.columns if c.name != index_col
        }
        stmt = stmt.on_conflict_do_update(index_elements=[index_col], set_=update_cols)
        db.execute(stmt)


def seed_database(db: Session, data_dir: Path = DEFAULT_DATA_DIR) -> tuple[int, int]:
    """Upsert all restaurants and dishes from JSON. Returns (restaurant_count, dish_count)."""
    restaurants_raw = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))

    restaurant_rows = [
        {
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "cuisine": r["cuisine"],
            "lat": float(r["lat"]),
            "lng": float(r["lng"]),
            "rating": float(r["rating"]),
            "open_hours": r["open_hours"],
            "is_open": bool(r["is_open"]),
            "price_band": int(r["price_band"]),
            "description_raw": r.get("description", ""),
        }
        for r in restaurants_raw
    ]
    _bulk_upsert(db, Restaurant, restaurant_rows)

    dish_rows = [
        {
            "id": d["id"],
            "restaurant_id": d["restaurant_id"],
            "name": d["name"],
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]),
            "allergens": list(d.get("allergens", [])),
            "price": int(d["price"]),
            "prep_minutes": int(d["prep_minutes"]),
            "rating": float(d["rating"]),
        }
        for d in dishes_raw
    ]
    _bulk_upsert(db, Dish, dish_rows)

    db.commit()
    return len(restaurant_rows), len(dish_rows)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        r_count, d_count = seed_database(db)
    logger.info("Seeded %d restaurants and %d dishes.", r_count, d_count)


if __name__ == "__main__":
    main()
