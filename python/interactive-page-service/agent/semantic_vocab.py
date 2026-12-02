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

# 半径类型（与 fieldSemantic.radiusKind.enum 一致）
RADIUS_KINDS = ("strike", "recon")

# 内置状态规范键（page-kit 的 STATUS_STYLES 注册表；自定义状态需配 valueStyles）
STATUS_BUILTIN_KEYS = ("destroyed", "miss", "critical", "heavy", "light")
