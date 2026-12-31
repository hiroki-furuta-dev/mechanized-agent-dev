import pytest

from mechanized_agent_dev.boundary import (
    DuplicateKey,
    items,
    json_rows,
    json_unique,
    strings,
    table,
)


def test_json_unique_reports_duplicate_key() -> None:
    with pytest.raises(DuplicateKey, match=r"^a$"):
        json_unique('{"a": 1, "a": 2}')


def test_json_unique_allows_same_key_in_separate_objects() -> None:
    assert json_unique('[{"a": 1}, {"a": 2}]') == [{"a": 1}, {"a": 2}]


def test_json_rows_keeps_only_the_tables() -> None:
    assert json_rows('WARNING\n{"a": 1}\n\n[1]\n{"b": 2}\n{"c"') == [{"a": 1}, {"b": 2}]


def test_strings_preserves_order_as_tuple() -> None:
    assert strings(["x", "y"]) == ("x", "y")


def test_strings_rejects_invalid_elements() -> None:
    assert strings(["x", ""]) is None
    assert strings(["x", 1]) is None


def test_table_requires_dict_and_converts_keys_to_strings() -> None:
    assert table([1]) is None
    assert table({1: "x"}) == {"1": "x"}


def test_items_requires_list() -> None:
    assert items({"a": 1}) is None
    assert items([1]) == [1]
