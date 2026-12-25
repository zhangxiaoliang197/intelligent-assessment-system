"""与语义注解规范（semantic-schema.json）对齐的枚举常量。

定位：Python 侧唯一的 entityKind / 字段 role / 内置状态键来源，
供技能加载（skill_catalog）等需要"取值域校验"的模块引用。

作用：避免 semantic-schema.json、skill_catalog、admin 注解草稿三处各写一份导致漂移；
契约由 tests/test_semantic_vocab.py 在仓库内比对 schema 文件保证（文件缺失时跳过）。
"""

# 数据集实体大类（与 $defs.entityKind.enum 完全一致）
# 前 10 个为存量值，后 8 个对齐 MIL-STD-2525 符号集（第 7 批新增，只增不改）
ENTITY_KINDS = (
    "air", "ground_facility", "base", "unit", "person",
    "organization", "task", "area", "resource", "other",
    "sea_surface", "sea_subsurface", "land_unit", "land_equipment",
    "installation", "space", "sensor", "event",
)

# 象形符号键（与 $defs.symbol.enum、page-kit.js 的 SIT_SHAPES 三方一致）
# 顺序必须与 schema enum 保持相同，契约测试逐项比对。
SYMBOL_KEYS = (
    "fighter", "awacs", "recon", "bomber", "base", "sam", "radar",
    "coastal", "flag", "depot", "fuel", "anchor", "runway", "tower",
    "boom", "cross", "magnifier", "ring", "dot",
    "square", "diamond", "triangle", "hex", "boat", "source",
    "transport", "tanker", "helicopter", "uav",
    "carrier", "destroyer", "frigate", "amphibious", "supply_ship", "patrol_boat",
    "submarine", "uuv",
    "infantry", "armor", "artillery", "air_defense", "engineer", "signal",
    "logistics", "medical", "hq",
    "airbase", "naval_base", "missile_site", "command_post", "hospital",
    "satellite", "cyber", "jamming", "warning",
)

# 字段角色（与 $defs.fieldSemantic.properties.role.enum 完全一致）
FIELD_ROLES = (
    "id", "name", "time", "lng", "lat", "radius", "seq", "measure",
    "dimension", "faction", "status", "altitude", "speed", "heading", "path",
)

# 事件家族：eventKind → 中文类型名与默认图形符号
# 与 semantic-schema.json 的 symbolMeta.eventLabel、page-kit.js 的 EVENT_FAMILIES 保持一致，
# 避免图例叫“探测事件”、弹窗却显示“打击事件”的口径分裂。
EVENT_FAMILIES = {
    "detect": {"label": "探测事件", "shape": "radar"},
    "recon": {"label": "侦察事件", "shape": "magnifier"},
    "strike": {"label": "打击事件", "shape": "boom"},
    "damage": {"label": "毁伤事件", "shape": "cross"},
    "warning": {"label": "告警事件", "shape": "warning"},
    "jamming": {"label": "干扰事件", "shape": "jamming"},
    "cyber": {"label": "网络事件", "shape": "cyber"},
    "generic": {"label": "事件", "shape": "boom"},
}

# 事件符号键 → 事件家族（注解 symbol/symbolDefault 命中时优先使用）
EVENT_SYMBOL_FAMILIES = {
    "radar": "detect",
    "magnifier": "recon",
    "boom": "strike",
    "cross": "damage",
    "warning": "warning",
    "jamming": "jamming",
    "cyber": "cyber",
}

# 旧事件 unitKind → 事件家族（兼容历史页面与显式旧注解）
EVENT_KIND_FAMILIES = {
    "event_strike": "strike",
    "event_damage": "damage",
    "event_recon": "recon",
}

# 半径类型（与 fieldSemantic.radiusKind.enum 一致）
RADIUS_KINDS = ("strike", "recon")

# 内置状态规范键（page-kit 的 STATUS_STYLES 注册表；自定义状态需配 valueStyles）
STATUS_BUILTIN_KEYS = ("destroyed", "miss", "critical", "heavy", "light")
