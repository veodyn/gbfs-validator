from __future__ import annotations

from collections.abc import Callable
from typing import Any

from gbfs_validator.schema.formats import FORMATS
from gbfs_validator.schema.jsontypes import is_number, is_type, json_eq, search

Predicate = Callable[[Any], bool]

_TYPE_CLASSES: dict[str, type] = {"object": dict, "array": list, "string": str, "boolean": bool}


def build_predicate(schema: Any) -> Predicate:
    if schema is False:
        return _never
    if not isinstance(schema, dict):
        return _always
    checks = [build(schema) for keywords, build in _BUILDERS if not keywords.isdisjoint(schema)]
    if not checks:
        return _always
    return checks[0] if len(checks) == 1 else _all_of(checks)


def _always(_value: Any) -> bool:
    return True


def _never(_value: Any) -> bool:
    return False


def _all_of(checks: list[Predicate]) -> Predicate:
    def run(value: Any) -> bool:
        for check in checks:  # noqa: SIM110
            if not check(value):
                return False
        return True

    return run


def _type(schema: dict[str, Any]) -> Predicate:
    declared = schema["type"]
    if isinstance(declared, list):
        return lambda value: any(is_type(value, name) for name in declared)
    expected = _TYPE_CLASSES.get(declared)
    if expected is None:
        return lambda value: is_type(value, declared)
    return lambda value: isinstance(value, expected)


def _enum(schema: dict[str, Any]) -> Predicate:
    values = schema["enum"]
    if all(isinstance(allowed, str) for allowed in values):
        names = frozenset(values)
        return lambda value: isinstance(value, str) and value in names
    return lambda value: any(json_eq(value, allowed) for allowed in values)


def _const(schema: dict[str, Any]) -> Predicate:
    expected = schema["const"]
    return lambda value: json_eq(value, expected)


def _number(schema: dict[str, Any]) -> Predicate:
    minimum = schema.get("minimum", float("-inf"))
    maximum = schema.get("maximum", float("inf"))
    return lambda value: not is_number(value) or not (value < minimum or value > maximum)


def _string(schema: dict[str, Any]) -> Predicate:
    shortest = schema.get("minLength", 0)
    longest = schema.get("maxLength", float("inf"))
    pattern = schema.get("pattern")
    has_format = FORMATS.get(schema.get("format", ""), _always)

    def run(value: Any) -> bool:
        if not isinstance(value, str):
            return True
        if not shortest <= len(value) <= longest:
            return False
        if pattern is not None and not search(pattern, value):
            return False
        return has_format(value)

    return run


def _object(schema: dict[str, Any]) -> Predicate:
    required = schema.get("required", [])
    fewest = schema.get("minProperties", 0)
    most = schema.get("maxProperties", float("inf"))
    properties = _properties(schema)

    def run(value: Any) -> bool:
        if not isinstance(value, dict):
            return True
        for name in required:
            if name not in value:
                return False
        return fewest <= len(value) <= most and properties(value)

    return run


def _properties(schema: dict[str, Any]) -> Predicate:
    named = {key: build_predicate(sub) for key, sub in schema.get("properties", {}).items()}
    patterns = [
        (pattern, build_predicate(sub))
        for pattern, sub in schema.get("patternProperties", {}).items()
    ]
    additional = build_predicate(schema.get("additionalProperties", True))

    def named_only(value: dict[str, Any]) -> bool:
        for key, item in value.items():
            check = named.get(key)
            if check is not None and not check(item):
                return False
        return True

    def every_key(value: dict[str, Any]) -> bool:
        for key, item in value.items():
            checks = [sub for pattern, sub in patterns if search(pattern, key)]
            if key in named:
                checks.append(named[key])
            if not all(check(item) for check in checks or [additional]):
                return False
        return True

    return every_key if patterns or additional is not _always else named_only


def _array(schema: dict[str, Any]) -> Predicate:
    fewest = schema.get("minItems", 0)
    most = schema.get("maxItems", float("inf"))
    items = schema.get("items", True)
    is_tuple = isinstance(items, list)
    leading = [build_predicate(sub) for sub in items] if is_tuple else []
    rest = build_predicate(schema.get("additionalItems", True) if is_tuple else items)

    def run(value: Any) -> bool:
        if not isinstance(value, list):
            return True
        if not fewest <= len(value) <= most:
            return False
        if not all(check(item) for check, item in zip(leading, value, strict=False)):
            return False
        return rest is _always or all(map(rest, value[len(leading) :] if leading else value))

    return run


def _all(schema: dict[str, Any]) -> Predicate:
    return _all_of([build_predicate(sub) for sub in schema["allOf"]])


def _any(schema: dict[str, Any]) -> Predicate:
    branches = [build_predicate(sub) for sub in schema["anyOf"]]
    return lambda value: any(branch(value) for branch in branches)


def _one(schema: dict[str, Any]) -> Predicate:
    branches = [build_predicate(sub) for sub in schema["oneOf"]]
    return lambda value: sum(branch(value) for branch in branches) == 1


def _not(schema: dict[str, Any]) -> Predicate:
    rejected = build_predicate(schema["not"])
    return lambda value: not rejected(value)


def _if(schema: dict[str, Any]) -> Predicate:
    condition = build_predicate(schema["if"])
    then = build_predicate(schema.get("then", True))
    otherwise = build_predicate(schema.get("else", True))
    return lambda value: then(value) if condition(value) else otherwise(value)


def _dependencies(schema: dict[str, Any]) -> Predicate:
    dependencies = {
        key: build_predicate({"required": sub} if isinstance(sub, list) else sub)
        for key, sub in schema["dependencies"].items()
    }
    return lambda value: (
        not isinstance(value, dict)
        or all(check(value) for key, check in dependencies.items() if key in value)
    )


def _contains(schema: dict[str, Any]) -> Predicate:
    wanted = build_predicate(schema["contains"])
    return lambda value: not isinstance(value, list) or any(map(wanted, value))


_BUILDERS: tuple[tuple[frozenset[str], Callable[[dict[str, Any]], Predicate]], ...] = (
    (frozenset({"type"}), _type),
    (frozenset({"enum"}), _enum),
    (frozenset({"const"}), _const),
    (frozenset({"minimum", "maximum"}), _number),
    (frozenset({"minLength", "maxLength", "pattern", "format"}), _string),
    (
        frozenset(
            {
                "required",
                "minProperties",
                "maxProperties",
                "properties",
                "patternProperties",
                "additionalProperties",
            }
        ),
        _object,
    ),
    (frozenset({"minItems", "maxItems", "items"}), _array),
    (frozenset({"allOf"}), _all),
    (frozenset({"anyOf"}), _any),
    (frozenset({"oneOf"}), _one),
    (frozenset({"not"}), _not),
    (frozenset({"if"}), _if),
    (frozenset({"dependencies"}), _dependencies),
    (frozenset({"contains"}), _contains),
)
