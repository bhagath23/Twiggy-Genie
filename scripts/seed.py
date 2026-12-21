import json
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert

from backend.app.db.session import engine
from backend.app.models.entities import Dish, Restaurant
from scripts.validate_dataset import DATA, validate_dataset


def seed(target: Engine) -> dict[str, int]:
    if validate_dataset().errors:
        raise ValueError("Invalid dataset. Run scripts/validate_dataset.py for details.")
    counts = {}
    with target.begin() as conn:
        for model, name in ((Restaurant, "restaurants"), (Dish, "dishes")):
            rows = json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
            for row in rows:
                row.pop("description", None)
            table = model.__table__
            stmt = insert(table)
            conn.execute(stmt.on_conflict_do_update(
                index_elements=[table.c.id],
                set_={key: stmt.excluded[key] for key in rows[0] if key != "id"},
            ), rows)
            counts[name] = conn.scalar(select(func.count()).select_from(table))
            if counts[name] != len(rows):
                raise ValueError(f"Unexpected existing IDs in {name}. Seed rolled back.")
    return counts


if __name__ == "__main__":
    print(seed(engine()))
