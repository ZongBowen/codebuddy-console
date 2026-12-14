from alembic import context

from app.core.config import load_settings
from app.core.database import Base, open_database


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
    context.configure(url="sqlite://", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    migrate = has_revision_target()
    with (
        open_database(load_settings().data_dir, mode="rwc" if migrate else "ro") as engine,
        engine.connect() as connection,
    ):
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            # 空库上执行 check 时也不能让 Alembic 自动创建版本表。
            dont_mutate=not migrate,
        )
        with context.begin_transaction():
            context.run_migrations()
