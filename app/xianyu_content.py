from __future__ import annotations

import re


_PLATFORM_BOILERPLATE_OPENINGS = (
    "闲鱼，中国领先的闲置二手交易平台",
    "闲鱼是阿里巴巴旗下闲置交易平台",
)


def is_xianyu_platform_boilerplate(value: str) -> bool:
    """Return True for Xianyu landing-page copy, never listing copy."""
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return False
    if any(opening.replace(" ", "") in text for opening in _PLATFORM_BOILERPLATE_OPENINGS):
        return True
    markers = (
        "闲置二手交易平台",
        "闲鱼累计用户数",
        "每天都有400万件闲置物品",
        "闲鱼简历功能",
    )
    return sum(marker in text for marker in markers) >= 2

