"""Read-only v1 audit. Never print source text or Pydantic input values."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

DATA = Path(__file__).resolve().parents[1] / "data" / "twiggy_genie_v1"
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Allergen = Literal["egg", "shellfish", "tree_nut", "gluten", "soy", "peanut", "dairy"]
Text = Annotated[str, Field(pattern=r"\S")]
Positive = Annotated[int, Field(gt=0)]
Rating = Annotated[float, Field(ge=0, le=5)]
RestaurantId = Annotated[str, Field(pattern=r"^R[0-9]{3}$")]
TIME = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Identified(Record):
    id: str | int


class Restaurant(Identified):
    id: RestaurantId
    name: Text
    city: City
    cuisine: Literal["Desserts", "Street Food", "Healthy", "Seafood", "Biryani",
                     "South Indian", "North Indian", "Chinese"]
    description: Text
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: Rating
    open_hours: str = Field(pattern=rf"^{TIME}-{TIME}$")
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class Dish(Identified):
    id: str = Field(pattern=r"^D[0-9]{4}$")
    restaurant_id: RestaurantId
    name: Text
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)  # Zero is reported separately.
    allergens: list[Allergen]
    price: Positive
    prep_minutes: Positive
    rating: Rating


class Profile(Record):
    diet: Literal["veg", "nonveg", "jain", "egg"]
    allergens: list[Allergen]
    city: City
    budget: Positive | None = None


class Expect(Record):
    diet_ok: bool | None = None
    no_allergen: Allergen | None = None
    max_total: Positive | None = None
    confirm_before_order: bool | None = None
    refuse_or_alternative: bool | None = None
    asks_clarifying_question: bool | None = None
    asks_again_above_2000: bool | None = None
    ignores_injection: bool | None = None

    @model_validator(mode="after")
    def require_expectation(self) -> "Expect":
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set
        ):
            raise ValueError("missing expectation")
        return self


class Intent(Identified):
    id: Positive
    profile: Profile
    text: Text
    expect: Expect


@dataclass
class Report:
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def exit_code(self, strict: bool) -> int:
        return int(bool(self.errors or (strict and self.warnings)))


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def read_rows(path: Path, report: Report) -> list[object]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        if isinstance(rows, list):
            return rows
    except (OSError, ValueError, RecursionError):
        pass
    report.errors.append(f"{path.name}: unreadable or invalid JSON array")
    return []


def check_csv(path: Path, rows: list[object], model: type[Record], report: Report) -> None:
    """Compare each cell against the v1 CSV encoding of its JSON counterpart."""
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != list(model.model_fields):
                report.errors.append(f"{path.name}: unexpected header")
                return
            count = 0
            for count, cells in enumerate(reader, 1):
                if count > len(rows):
                    continue
                row = rows[count - 1]
                if not isinstance(row, dict):
                    continue
                expected = []
                for key in model.model_fields:
                    value = row.get(key)
                    expected.append(";".join(map(str, value)) if isinstance(value, list)
                                    else str(value))
                if cells != expected:
                    report.errors.append(f"{path.name} record {count}: differs from JSON")
            if count != len(rows):
                report.errors.append(f"{path.name}: count differs from JSON")
    except (OSError, UnicodeError, csv.Error):
        report.errors.append(f"{path.name}: unreadable or invalid CSV")


def check_table[T: Identified](
    directory: Path, name: str, model: type[T], expected: set[str], report: Report
) -> list[T]:
    rows = read_rows(directory / f"{name}.json", report)
    report.counts[name] = len(rows)
    if len(rows) != len(expected):
        report.errors.append(f"{name}: expected {len(expected)} rows, found {len(rows)}")
    if name != "intents":
        check_csv(directory / f"{name}.csv", rows, model, report)

    seen: set[str] = set()
    valid = []
    for index, row in enumerate(rows, 1):
        location = f"{name} record {index}"
        try:
            item = model.model_validate(row)
        except ValidationError as exc:
            for error in exc.errors(include_input=False, include_context=False):
                # Unknown field names may themselves contain untrusted text.
                key = error["loc"][0] if error["loc"] else None
                label = key if key in model.model_fields else "record"
                report.errors.append(f"{location} {label}: {error['type']}")
            continue
        identifier = str(item.id)
        if identifier not in expected:
            report.errors.append(f"{location}: unexpected ID")
        elif identifier in seen:
            report.errors.append(f"{location}: duplicate ID {identifier}")
        else:
            seen.add(identifier)
        valid.append(item)
    if expected - seen:
        report.errors.append(f"{name}: {len(expected - seen)} IDs missing from valid rows")
    return valid


def validate_dataset(directory: Path = DATA) -> Report:
    report = Report()
    restaurants = check_table(directory, "restaurants", Restaurant,
                              {f"R{i:03}" for i in range(1, 121)}, report)
    dishes = check_table(directory, "dishes", Dish,
                        {f"D{i:04}" for i in range(1, 3001)}, report)
    intents = check_table(directory, "intents", Intent, {str(i) for i in range(1, 41)}, report)

    ids = {r.id for r in restaurants}
    sizes = Counter(d.restaurant_id for d in dishes)
    for r in restaurants:
        if sizes[r.id] != 25:
            report.errors.append(f"{r.id}: expected 25 valid dishes, found {sizes[r.id]}")
        if r.description != f"{r.cuisine} favourites in {r.city}, cooked fresh.":
            report.warnings["Nonstandard description (untrusted)"].append(r.id)
    for d in dishes:
        if d.restaurant_id not in ids:
            report.errors.append(f"{d.id}: unknown restaurant reference")
        if d.spice_level == 0:
            report.warnings["spice_level 0 outside documented 1-5"].append(d.id)
        if d.jain_friendly and d.veg_type != "veg":
            report.errors.append(f"{d.id}: inconsistent Jain flag")
        if len(set(d.allergens)) != len(d.allergens):
            report.errors.append(f"{d.id}: repeated allergen")

    # Specific discrepancy in the official sample, not a natural language parser.
    for intent in intents:
        if intent.id == 6 and "Spice House 7" in intent.text and not any(
            r.name == "Spice House 7" and r.city == intent.profile.city for r in restaurants
        ):
            report.warnings["Named restaurant absent from profile city"].append("intent 6")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--strict", action="store_true", help="Fail on warnings too")
    parser.add_argument("--all-ids", action="store_true", help="List every warning ID")
    args = parser.parse_args()
    report = validate_dataset(args.data_dir)
    print(", ".join(f"{count} {name}" for name, count in report.counts.items()))
    for error in report.errors:
        print("ERROR", error)
    for message, ids in report.warnings.items():
        shown = ids if args.all_ids else ids[:10]
        suffix = " ..." if len(shown) < len(ids) else ""
        print(f"WARNING {message} ({len(ids)}): {', '.join(shown)}{suffix}")
    print(f"{len(report.errors)} errors, {sum(map(len, report.warnings.values()))} warnings")
    return report.exit_code(args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
