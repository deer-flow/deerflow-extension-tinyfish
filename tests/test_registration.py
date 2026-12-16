from importlib.metadata import entry_points

from deerflow_extension_tinyfish import install
from deerflow_extension_tinyfish.tools import web_fetch_tool, web_search_tool


def test_entry_point_targets_install():
    (entry,) = [item for item in entry_points(group="deerflow.extensions") if item.name == "tinyfish"]
    assert entry.value == "deerflow_extension_tinyfish:install"
    assert install.__deerflow_api__ == "0.2.0"


def test_install_registers_nothing():
    class Registry:
        def __getattr__(self, name):
            raise AssertionError(f"install called registry.{name}")

    assert install(Registry(), {}) is None


def test_tools_use_the_host_tool_names():
    assert web_search_tool.name == "web_search"
    assert web_fetch_tool.name == "web_fetch"


def test_tool_schemas_expose_only_model_arguments():
    assert set(web_search_tool.args_schema.model_json_schema()["properties"]) == {"query", "max_results", "time_range"}
    assert set(web_fetch_tool.args_schema.model_json_schema()["properties"]) == {"url"}
