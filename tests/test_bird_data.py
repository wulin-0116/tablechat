"""BIRD 数据相关测试。没下载 BIRD 时自动跳过。"""

import pytest

from tablechat import db
from tablechat.config import BIRD_QUESTIONS

pytestmark = pytest.mark.skipif(not BIRD_QUESTIONS.exists(), reason="未下载 BIRD")


def test_all_11_databases_have_schema_and_descriptions():
    from tablechat.bird import load_questions

    db_ids = {q.db_id for q in load_questions()}
    assert len(db_ids) == 11
    for d in db_ids:
        path = db.bird_db_path(d)
        tables = db.list_tables(path)
        descs = db.load_descriptions(path)
        assert tables, d
        # 每张表都应该能匹配到说明文件（大小写不敏感）
        assert {t.lower() for t in tables} <= set(descs), d


def test_tool_gets_db_path_from_config_not_from_model():
    from tablechat.graph.react import make_config, sql_db_query

    path = db.bird_db_path("superhero")
    # 模型只能看到 query 参数；db_path 来自 config
    assert "config" not in sql_db_query.tool_call_schema.model_json_schema()["properties"]
    out = sql_db_query.invoke({"query": "SELECT COUNT(*) FROM superhero"}, make_config(path))
    assert out.splitlines()[1].isdigit()
