from alembic import context

from app.accounts import models as account_models  # noqa: F401 注册账户表
from app.core.config import load_settings
from app.core.database import Base, open_database
from app.departments import models as department_models  # noqa: F401 注册研发处表
from app.directory import models as directory_models  # noqa: F401 注册目录表
from app.quotas import models as quota_models  # noqa: F401 注册调额表
from app.usage import models as usage_models  # noqa: F401 注册周期和查询范围表


def has_revision_target() -> bool:
    # CLI 和 Python 调用都通过迁移目标区分写入与诊断。目标 base 会解析为 None。
    try:
        context.get_revision_argument()
    except KeyError as exc:
        if exc.args != ("destination_rev",):
            raise
        return False
    return True


if context.is_offline_mode():
    context.configure(
        url="sqlite://", target_metadata=Base.metadata, literal_binds=True, transactional_ddl=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    migrate = has_revision_target()
    with (
        open_database(load_settings().data_dir, mode="rwc" if migrate else "ro") as engine,
        engine.begin() as connection,
    ):
        # sqlite3 默认不会为 DDL 自动开启事务。让建表、索引和版本更新一起提交。
        if migrate:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            # 空库上执行 check 时也不能让 Alembic 自动创建版本表。
            dont_mutate=not migrate,
        )
        context.run_migrations()
