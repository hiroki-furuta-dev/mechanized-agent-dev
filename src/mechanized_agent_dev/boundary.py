import json
import tomllib
from typing import TypeGuard


def json_value(text: str) -> object:
    value: object = json.loads(text)
    return value


def toml_table(text: str) -> dict[str, object]:
    return dict(tomllib.loads(text))


def json_rows(text: str) -> list[dict[str, object]]:
    found = list[dict[str, object]]()
    for line in text.splitlines():
        try:
            row = table(json_value(line))
        except json.JSONDecodeError:
            continue
        if row is not None:
            found.append(row)
    return found


class DuplicateKey(ValueError):
    pass


def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        raise DuplicateKey(", ".join(repeated))
    return dict(pairs)


def json_unique(text: str) -> object:
    value: object = json.loads(text, object_pairs_hook=unique_pairs)
    return value


def is_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def table(value: object) -> dict[str, object] | None:
    if not is_table(value):
        return None
    return {str(key): item for key, item in value.items()}


def items(value: object) -> list[object] | None:
    return value if is_list(value) else None


def strings(value: object) -> tuple[str, ...] | None:
    listed = items(value)
    if listed is None:
        return None
    found = tuple(item for item in listed if isinstance(item, str) and item)
    return found if len(found) == len(listed) else None
