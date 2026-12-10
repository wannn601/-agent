"""SQL 只读守卫测试。"""

from __future__ import annotations

import pytest

from app.agent.tools import SqlGuardError, sql_guard


def test_select_allowed_and_wrapped() -> None:
    guarded = sql_guard("SELECT * FROM t_data")
    assert "LIMIT 5000" in guarded
    assert "t_data" in guarded


def test_select_with_limit_not_double_wrapped() -> None:
    guarded = sql_guard("SELECT * FROM t_data LIMIT 10")
    assert guarded.count("LIMIT") == 1


def test_with_cte_allowed() -> None:
    guarded = sql_guard("WITH x AS (SELECT 1 AS a) SELECT * FROM x")
    assert "LIMIT 5000" in guarded


def test_pragma_table_info_allowed() -> None:
    assert sql_guard("PRAGMA table_info(t_data)").lower().startswith("pragma table_info")


def test_pragma_other_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("PRAGMA writable_schema=ON")


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE t_data",
        "UPDATE t_data SET a = 1",
        "DELETE FROM t_data",
        "INSERT INTO t_data VALUES (1)",
        "ALTER TABLE t_data ADD COLUMN x TEXT",
        "CREATE TABLE x (a INT)",
        "REPLACE INTO t_data VALUES (1)",
        "ATTACH DATABASE 'x.db' AS x",
        "VACUUM",
    ],
)
def test_write_operations_rejected(sql: str) -> None:
    with pytest.raises(SqlGuardError):
        sql_guard(sql)


def test_comment_obfuscation_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("/* 正常查询 */ DROP TABLE t_data")
    with pytest.raises(SqlGuardError):
        sql_guard("-- 先查一下\nDELETE FROM t_data")


def test_multiple_statements_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("SELECT 1; DROP TABLE t_data")
    with pytest.raises(SqlGuardError):
        sql_guard("SELECT 1; SELECT 2")


def test_case_mixed_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("dRoP tAbLe t_data")
    assert sql_guard("SeLeCt 1") .startswith("SELECT * FROM (")


def test_keyword_inside_string_allowed() -> None:
    guarded = sql_guard("SELECT 'DROP TABLE t_data' AS note")
    assert "DROP TABLE t_data" in guarded


def test_empty_sql_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("   ")


def test_unclosed_string_rejected() -> None:
    with pytest.raises(SqlGuardError):
        sql_guard("SELECT '未闭合")
