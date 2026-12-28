"""
What Django's own tests cannot find here, and why.

`django_test_expected_failures` and `django_test_skips` are how Django lets an engine say it. An expected failure that
passes is an error of the run: this list cannot grow old.
"""

_POSTGRESQL = "backends.postgresql.tests.Tests"
_CURSORS = "backends.postgresql.test_server_side_cursors.ServerSideCursorsPostgres"
_HEALTH = "backends.base.test_base.ConnectionHealthChecksTests"

_ANY = {
    # they call `asyncio.run`, and the whole run is inside of one
    "async.tests.ViewTests.test_http_method_not_allowed_responds_correctly",
    "async.tests.ViewTests.test_options_handler_responds_correctly",
    # the pool looks at the health of a connection, when it gives it
    f"{_HEALTH}.test_health_checks_enabled",
    f"{_HEALTH}.test_set_autocommit_health_checks_enabled",
}

_ANY_POSTGRESQL = {
    # the pool of psycopg, which is not used
    f"{_POSTGRESQL}.test_connect_pool",
    f"{_POSTGRESQL}.test_connect_pool_set_to_true",
    f"{_POSTGRESQL}.test_pool_check_can_be_overridden",
    f"{_POSTGRESQL}.test_pool_options_not_mutated",
    f"{_POSTGRESQL}.test_pooling_health_checks",
    f"{_POSTGRESQL}.test_pooling_not_support_persistent_connections",
    # they look for the classes of the sync cursors
    f"{_POSTGRESQL}.test_connect_custom_cursor_factory",
    f"{_POSTGRESQL}.test_connect_server_side_binding",
}

FAILURES = {
    "asyncpg": _ANY
    | _ANY_POSTGRESQL
    | {
        # the time zone is given with the connection: `RESET TIMEZONE` goes back to it
        f"{_POSTGRESQL}.test_bypass_timezone_configuration",
        # they count the cursors of the server, where asyncpg has one for the query that counts
        f"{_CURSORS}.test_closed_server_side_cursor",
        f"{_CURSORS}.test_server_side_cursor",
        f"{_CURSORS}.test_server_side_cursor_many_cursors",
        f"{_CURSORS}.test_server_side_cursors_setting",
        f"{_CURSORS}.test_values",
        f"{_CURSORS}.test_values_list",
        f"{_CURSORS}.test_values_list_fields_not_equal_to_names",
        f"{_CURSORS}.test_values_list_flat",
        # the error of a parameter that the server refuses in this place: it is written in the query here
        f"{_CURSORS}.test_server_side_binding",
    },
    "psycopg": _ANY | _ANY_POSTGRESQL,
    "aiomysql": _ANY
    | {
        # it waits for a query of each `init_connection_state`: one connection of the pool has it once
        "backends.mysql.tests.IsolationLevelTests.test_auto_is_null_auto_config",
        # mysqlclient gives bytes there and PyMySQL text, for the same SQL
        "backends.mysql.test_schema.SchemaEditorTests.test_quote_value",
    },
}

SKIPS = {
    "They give a connection to another thread, or say that it may be, for the rest of the run as well.": {
        "backends.tests.ThreadTests.test_closing_non_shared_connections",
        "backends.tests.ThreadTests.test_connections_thread_local",
        "backends.tests.ThreadTests.test_default_connection_thread_local",
        "backends.tests.ThreadTests.test_pass_connection_between_threads",
        "backends.tests.ThreadTests.test_thread_sharing_count",
        "servers.tests.LiveServerTestCloseConnectionTest.test_closes_connections",
    },
    # tests/engines/test_orm.py has the same test
    "It forbids the connection of the run, before Django looks whether the code is async.": {
        "async.tests.DatabaseConnectionTest.test_get_async_connection",
    },
}
