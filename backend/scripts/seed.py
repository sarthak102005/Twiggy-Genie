"""Idempotent seed script for restaurants.json and dishes.json.

Preserves exact dataset IDs (R001..R120, D0001..D3000) and stores restaurant
descriptions only in description_raw (never exposed via API, MCP, or LLM).

Usage (from backend/):
    python -m scripts.seed
"""

import json
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import Base, Dish, Restaurant
from app.db.session import get_engine, get_session_factory

logger = logging.getLogger(__name__)
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def seed_database(db: Session, data_dir: Path = DEFAULT_DATA_DIR) -> tuple[int, int]:
    """Upsert all restaurants and dishes from JSON. Returns (restaurant_count, dish_count)."""
    restaurants_raw = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))

    for r in restaurants_raw:
        db.merge(
            Restaurant(
                id=r["id"],
                name=r["name"],
                city=r["city"],
                cuisine=r["cuisine"],
                lat=float(r["lat"]),
                lng=float(r["lng"]),
                rating=float(r["rating"]),
                open_hours=r["open_hours"],
                is_open=bool(r["is_open"]),
                price_band=int(r["price_band"]),
                description_raw=r.get("description", ""),
            )
        )

    db.flush()

    for d in dishes_raw:
        db.merge(
            Dish(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens=list(d.get("allergens", [])),
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
            )
        )

    db.commit()
    return len(restaurants_raw), len(dishes_raw)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        r_count, d_count = seed_database(db)
    logger.info("Seeded %d restaurants and %d dishes.", r_count, d_count)


if __name__ == "__main__":
    main()
