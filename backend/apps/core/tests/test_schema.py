"""The API document must keep generating cleanly: a new view without a describable shape fails here."""
from drf_spectacular.drainage import GENERATOR_STATS
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.validation import validate_schema


def test_openapi_schema_has_no_errors_or_warnings():
    GENERATOR_STATS.reset()
    schema = SchemaGenerator().get_schema(request=None, public=True)
    validate_schema(schema)
    problems = {"errors": list(GENERATOR_STATS._error_cache), "warnings": list(GENERATOR_STATS._warn_cache)}
    assert problems == {"errors": [], "warnings": []}
    assert len(schema["paths"]) > 100
