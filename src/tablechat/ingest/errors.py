"""入库阶段给用户看的错误。"""


class IngestError(Exception):
    """文件无法入库。信息直接展示给用户，要写清楚哪里不对、怎么改。"""
