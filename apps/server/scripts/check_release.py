"""停服后核对迁移和数据约束。只读已有库，不连接企业，不启动执行器。"""

from sqlalchemy.schema import CreateIndex

from app.core.config import load_settings
from app.core.database import check_database, open_database
from app.departments.models import Assignment
from app.directory.models import DirectorySyncRun
from app.quotas.models import QuotaOperationItem


def check_release() -> str:
    with open_database(load_settings().data_dir, mode="ro") as engine:
        revision = check_database(engine)
        with engine.connect() as db:
            if db.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 1:
                raise RuntimeError("外键检查未启用")
            if db.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("外键检查失败")
            if db.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
                raise RuntimeError("数据库完整性检查失败")

            # Alembic 不一定能识别同名、同列而 WHERE 条件不同的部分唯一索引。
            for model in (DirectorySyncRun, Assignment, QuotaOperationItem):
                for index in model.metadata.tables[model.__tablename__].indexes:
                    if not index.unique:
                        continue
                    expected = str(CreateIndex(index).compile(engine))
                    actual = db.exec_driver_sql(
                        "SELECT sql FROM sqlite_schema WHERE type='index' AND name=?",
                        (index.name,),
                    ).scalar_one_or_none()
                    if actual != expected:
                        raise RuntimeError(f"唯一索引缺失或定义不匹配 {index.name}")
    return revision


if __name__ == "__main__":
    head = check_release()
    print(f"发布检查通过 migration={head} 外键、完整性和部分唯一索引正常")
