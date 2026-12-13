"""只创建缺失的表，不升级或清理已有表。"""

from sqlalchemy import inspect

from deskbot_server.db.engine import init_engine
from deskbot_server.db.models import Base


def init_database() -> None:
    engine = init_engine()
    schema = inspect(engine)
    for name in schema.get_table_names():
        table = Base.metadata.tables.get(name)
        if table is None:
            continue
        columns = {c["name"]: c for c in schema.get_columns(name)}
        missing = set(table.c.keys()) - columns.keys()
        required = {
            key for key, col in columns.items()
            if key not in table.c and not col["nullable"] and col["default"] is None
        }
        if missing or required:
            fields = ", ".join(sorted(missing | required))
            raise RuntimeError(f"数据库表结构不匹配：{name} ({fields})。请使用当前结构的数据库或指定新的 DESKBOT_DB_PATH。")
    Base.metadata.create_all(bind=engine)
