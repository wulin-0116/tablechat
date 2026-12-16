"""D10：把用户上传的 CSV / Excel 转成“BIRD 格式的库”。

产物是一个会话目录：
    sessions/<uuid>/data.sqlite
    sessions/<uuid>/database_description/<表名>.csv   （与 BIRD 同格式的列说明）

这样 A0（graph/workflow.py）、db.py、guard.py 都不需要为上传场景做任何改动：
db.describe_schema 会自动读到列说明，查询照样走只读连接 + 授权器。

模块划分（按处理顺序）：
    reader.py   读文件，所有单元格转成文本（第 2 步）
    naming.py   表名 / 列名清洗（第 3 步）
    types.py    类型推断与值清洗（第 4 步）
    writer.py   写 SQLite + 生成说明 CSV（第 5 步）
"""

from tablechat.ingest.errors import IngestError

__all__ = ["IngestError"]
