from __future__ import annotations

import copy
import json
import pathlib
import random
from typing import Any

import pytest

from gbfs_validator.partials import get_partial_schema
from gbfs_validator.schema.applicators import apply_error_message
from gbfs_validator.schema.engine import Walker, validate_schema
from gbfs_validator.schema.keywords import Errors
from gbfs_validator.schema.predicate import Predicate, build_predicate
from gbfs_validator.validate import validate_file

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMAS = sorted((ROOT / "src/gbfs_validator/data/schemas").glob("*/*.json"))
AJV_CASES = json.loads((ROOT / "tests/fixtures/ajv/cases.json").read_text())

DOCUMENTS_PER_SCHEMA = 60
JUNK = [None, True, False, 0, 1, 1.0, 1.5, -1, "", "x", [], {}, [1], {"a": 1}]
STRINGS = ["https://a.b/c", "a@b.co", "2022-01-01", "2022-01-01T00:00:00Z", "en", "x"]
VEHICLE_TYPES = [
    {"vehicle_type_id": "x", "propulsion_type": "electric"},
    {"vehicle_type_id": "en", "propulsion_type": "human"},
]
PARTIAL_PARAMS: dict[str, dict[str, Any]] = {
    "required_vehicle_type_id": {"vehicleTypes": VEHICLE_TYPES},
    "required_vehicle_types_available": {"vehicleTypes": VEHICLE_TYPES},
    "required_store_uri": {"ios": True, "android": True},
    "pricing_plan_id": {"pricingPlans": [{"plan_id": "x"}]},
    "default_reserve_time_require": {"pricingPlansIdsWithReservationPrice": ["x"]},
}


class _WalksEveryItem(Walker):
    def item_predicate(self, schema: object) -> Predicate:  # pyright: ignore[reportImplicitOverride]
        return lambda _item: False


def _walk_everything(schema: Any, instance: object) -> Errors:
    out: Errors = []
    _WalksEveryItem().walk(schema, instance, "", "#", out)
    return out


def _assert_predicate_matches_walk(schema: Any, instance: object) -> None:
    expected = _walk_everything(schema, instance)
    assert build_predicate(schema)(instance) is (not expected), instance
    assert validate_schema(schema, instance) == expected, instance


def _patched(path: pathlib.Path) -> dict[str, Any]:
    version = path.parent.name.removeprefix("v")
    partials = [
        partial
        for stem, params in PARTIAL_PARAMS.items()
        if (partial := get_partial_schema(version, f"{path.stem}/{stem}", params))
    ]
    return validate_file(json.loads(path.read_text()), {}, partials)["schema"]


def _document(schema: Any, rng: random.Random) -> Any:
    if not isinstance(schema, dict) or rng.random() < 0.02:
        return copy.deepcopy(rng.choice(JUNK))
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return rng.choice(schema["enum"])
    declared = schema.get("type")
    kind = rng.choice(declared) if isinstance(declared, list) else declared
    if kind == "object" or "properties" in schema:
        required = schema.get("required", [])
        return {
            key: _document(sub, rng)
            for key, sub in schema.get("properties", {}).items()
            if rng.random() < (0.98 if key in required else 0.5)
        }
    if kind == "array":
        return [_document(schema.get("items"), rng) for _ in range(rng.randint(0, 3))]
    if kind in ("integer", "number"):
        return rng.choice([schema.get("minimum", 0), schema.get("maximum", 1), 1640995200])
    if kind == "boolean":
        return rng.random() < 0.5
    return rng.choice(STRINGS if kind == "string" else JUNK)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda path: f"{path.parent.name}/{path.stem}")
def test_predicate_matches_the_walk_on_every_shipped_schema(path: pathlib.Path) -> None:
    rng = random.Random(f"{path.parent.name}/{path.stem}")  # noqa: S311
    schema = _patched(path)
    for _ in range(DOCUMENTS_PER_SCHEMA):
        _assert_predicate_matches_walk(schema, _document(schema, rng))


@pytest.mark.parametrize(
    "case", [c for c in AJV_CASES if "schema" in c], ids=lambda case: case["name"]
)
def test_predicate_matches_the_walk_on_every_ajv_case(case: dict[str, Any]) -> None:
    for instance in [case["data"], *JUNK]:
        _assert_predicate_matches_walk(case["schema"], instance)
        _assert_predicate_matches_walk({"items": case["schema"]}, [instance, case["data"]])


KEYWORD_SCHEMAS: list[Any] = [
    True,
    False,
    {},
    {"type": ["string", "null"]},
    {"type": "integer"},
    {"enum": ["x", 1, None, [1], {"a": 1}]},
    {"const": 1},
    {"minimum": 1, "maximum": 1},
    {"minLength": 1, "maxLength": 1},
    {"pattern": "^x$"},
    {"format": "uri"},
    {"format": "unknown"},
    {"minProperties": 1},
    {"maxProperties": 0},
    {"additionalProperties": False},
    {"additionalProperties": {"type": "string"}},
    {"patternProperties": {"^a": {"type": "string"}}},
    {"properties": {"a": {"const": 1}}, "patternProperties": {"^a": {"type": "string"}}},
    {"properties": {"a": True}, "additionalProperties": False},
    {"minItems": 1},
    {"maxItems": 0},
    {"items": False},
    {"items": [], "additionalItems": False},
    {"items": [{"type": "string"}]},
    {"items": [True], "additionalItems": {"type": "string"}},
    {"allOf": [{"type": "integer"}, {"minimum": 1}]},
    {"anyOf": [{"type": "string"}, {"const": 1}]},
    {"oneOf": [{"type": "integer"}, {"minimum": 1}]},
    {"not": {"type": "string"}},
    {"if": {"type": "string"}, "then": {"const": "x"}},
    {"if": {"type": "string"}, "else": {"const": 1}},
    {"dependencies": {"a": ["b"]}},
    {"dependencies": {"a": {"minProperties": 2}}},
    {"contains": {"const": 1}},
    {"required": ["a"], "errorMessage": {"required": {"a": "a is needed"}}},
    {"required": ["a"], "errorMessage": "a is needed"},
]


@pytest.mark.parametrize("schema", KEYWORD_SCHEMAS, ids=json.dumps)
def test_predicate_matches_the_walk_on_every_keyword(schema: Any) -> None:
    for instance in [*JUNK, *STRINGS, [1, "x"], ["x", 1], {"a": "x"}, {"a": 1, "b": 2}]:
        _assert_predicate_matches_walk(schema, instance)


@pytest.mark.parametrize("message", ["custom", {"required": {"a": "custom"}}])
def test_error_message_never_reads_errors_from_earlier_items(message: Any) -> None:
    unreadable_earlier_error: dict[str, Any] = {}
    out: Errors = [unreadable_earlier_error]
    out += validate_schema({"required": ["a"]}, {})
    apply_error_message({"errorMessage": message}, "", "#", out, first_own_error=1)
    assert out[0] is unreadable_earlier_error
    assert [error["message"] for error in out[1:]] == ["custom"]
