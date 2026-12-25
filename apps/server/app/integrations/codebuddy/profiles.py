"""服务端允许使用的已核对上游读取配置。"""

from app.integrations.codebuddy.usage import SHANGHAI, ReadProfile

PROFILES = {
    "default": ReadProfile(name="default"),
    "e1-20261215": ReadProfile(
        daily_zone=SHANGHAI,
        batch_per_page=True,
        legacy_unlimited=True,
        e1_details=True,
        name="e1-20261215",
    ),
}


def get_profile(name: str) -> ReadProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError("未支持的 CodeBuddy 读取配置") from None
