import tomli_w


def test_the_added_dependency_writes_a_table() -> None:
    assert tomli_w.dumps({"name": "probe"}) == 'name = "probe"\n'
