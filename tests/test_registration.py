from deerflow_extension_tinyfish import install


def test_starter_installs_without_contributions():
    assert install(object(), {}) is None
