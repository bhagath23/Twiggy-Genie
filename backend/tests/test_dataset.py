import json
import shutil
from pathlib import Path

import pytest

from scripts.validate_dataset import DATA, validate_dataset


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    return shutil.copytree(DATA, tmp_path / "v1")


def test_original_dataset() -> None:
    report = validate_dataset()
    assert report.counts == {"restaurants": 120, "dishes": 3000, "intents": 40}
    assert not report.errors
    assert sorted(map(len, report.warnings.values())) == [1, 8, 430]
    assert report.exit_code(strict=False) == 0
    assert report.exit_code(strict=True) == 1


def test_invalid_catalog(dataset: Path) -> None:
    path = dataset / "dishes.json"
    dishes = json.loads(path.read_text(encoding="utf-8"))
    dishes.pop()
    dishes[0]["id"] = dishes[1]["id"]
    dishes[2]["restaurant_id"] = "R999"
    dishes[3].update(price=-1, prep_minutes=True, rating=6, allergens=["unknown"],
                     veg_type="invalid", spice_level=-1, extra=True)
    del dishes[4]["name"]
    path.write_text(json.dumps(dishes), encoding="utf-8")
    report = validate_dataset(dataset)
    errors = "\n".join(report.errors)
    assert report.exit_code(strict=False) == 1
    for issue in ("expected 3000", "duplicate ID", "unknown restaurant", "price:",
                  "prep_minutes:", "rating:", "allergens:", "veg_type:", "spice_level:",
                  "extra_forbidden", "name: missing", "differs from JSON"):
        assert issue in errors


def test_restaurants_and_redaction(dataset: Path) -> None:
    path = dataset / "restaurants.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["id"] = rows[1]["id"]
    rows[2].update(city="unknown", description=["UNTRUSTED_MARKER"])
    rows[3]["description"] = "UNTRUSTED_MARKER"
    path.write_text(json.dumps(rows), encoding="utf-8")
    report = validate_dataset(dataset)
    assert "UNTRUSTED_MARKER" not in repr(report)
    assert any("city:" in error for error in report.errors)
    assert any("duplicate ID" in error for error in report.errors)


def test_corrupt_intents_and_csv(dataset: Path) -> None:
    (dataset / "intents.json").write_text("{", encoding="utf-8")
    (dataset / "restaurants.csv").write_text("id,name", encoding="utf-8")
    errors = validate_dataset(dataset).errors
    assert any("intents.json" in error for error in errors)
    assert any("restaurants.csv" in error for error in errors)
