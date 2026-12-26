"""高校简称、省份规范名与办学层次标签映射；严格保护已完整出现的校名，不误改写子串。"""

import re

# 经核验的常见高校简称映射；仅在完整校名未出现且不破坏更长校名时展开。
UNIVERSITY_ALIASES: dict[str, str] = {
    "北大": "北京大学",
    "清华": "清华大学",
    "复旦": "复旦大学",
    "上交": "上海交通大学",
    "上交大": "上海交通大学",
    "交大": "上海交通大学",
    "浙大": "浙江大学",
    "南大": "南京大学",
    "中科大": "中国科学技术大学",
    "科大": "中国科学技术大学",
    "哈工大": "哈尔滨工业大学",
    "西交": "西安交通大学",
    "西交大": "西安交通大学",
    "人大": "中国人民大学",
    "国科大": "中国科学院大学",
    "北航": "北京航空航天大学",
    "北理": "北京理工大学",
    "北理工": "北京理工大学",
    "北师大": "北京师范大学",
    "北邮": "北京邮电大学",
    "北外": "北京外国语大学",
    "北科": "北京科技大学",
    "北工大": "北京工业大学",
    "北化": "北京化工大学",
    "北林": "北京林业大学",
    "北交大": "北京交通大学",
    "南开": "南开大学",
    "南邮": "南京邮电大学",
    "天大": "天津大学",
    "同济": "同济大学",
    "华师大": "华东师范大学",
    "华理": "华东理工大学",
    "上财": "上海财经大学",
    "上外": "上海外国语大学",
    "东大": "东南大学",
    "南航": "南京航空航天大学",
    "南理工": "南京理工大学",
    "武大": "武汉大学",
    "华科": "华中科技大学",
    "华中大": "华中科技大学",
    "中大": "中山大学",
    "华工": "华南理工大学",
    "华南理工": "华南理工大学",
    "川大": "四川大学",
    "成电": "电子科技大学",
    "重大": "重庆大学",
    "西工大": "西北工业大学",
    "西电": "西安电子科技大学",
    "厦大": "厦门大学",
    "山大": "山东大学",
    "海大": "中国海洋大学",
    "吉大": "吉林大学",
    "大工": "大连理工大学",
    "东师": "东北师范大学",
    "中南": "中南大学",
    "湖大": "湖南大学",
    "兰大": "兰州大学",
    "合工大": "合肥工业大学",
    "苏大": "苏州大学",
    "深大": "深圳大学",
    "南科大": "南方科技大学",
    "央财": "中央财经大学",
    "贸大": "对外经济贸易大学",
    "法大": "中国政法大学",
    "中传": "中国传媒大学",
}

# Neo4j Province 节点以简短规范名存储（如“广西”“北京”），此处将官方全称或带“省/市”表达归一。
PROVINCE_FULL_TO_SHORT: dict[str, str] = {
    "北京市": "北京",
    "天津市": "天津",
    "上海市": "上海",
    "重庆市": "重庆",
    "河北省": "河北",
    "山西省": "山西",
    "辽宁省": "辽宁",
    "吉林省": "吉林",
    "黑龙江省": "黑龙江",
    "江苏省": "江苏",
    "浙江省": "浙江",
    "安徽省": "安徽",
    "福建省": "福建",
    "江西省": "江西",
    "山东省": "山东",
    "河南省": "河南",
    "湖北省": "湖北",
    "湖南省": "湖南",
    "广东省": "广东",
    "海南省": "海南",
    "四川省": "四川",
    "贵州省": "贵州",
    "云南省": "云南",
    "陕西省": "陕西",
    "甘肃省": "甘肃",
    "青海省": "青海",
    "台湾省": "台湾",
    "内蒙古自治区": "内蒙古",
    "广西壮族自治区": "广西",
    "西藏自治区": "西藏",
    "宁夏回族自治区": "宁夏",
    "新疆维吾尔自治区": "新疆",
    "香港特别行政区": "香港",
    "澳门特别行政区": "澳门",
}

# 将自然语言中的层次与办学类型表达映射到图谱中实际的 honor_tags 取值。
HONOR_SYNONYMS: tuple[tuple[str, str], ...] = (
    ("985工程", "985工程"),
    ("985", "985工程"),
    ("211工程", "211工程"),
    ("211", "211工程"),
    ("双一流", "双一流"),
    ("普通本科", "普通本科"),
    ("专科（高职）", "专科（高职）"),
    ("高职", "专科（高职）"),
    ("专科", "专科（高职）"),
    ("公办", "公办"),
    ("民办", "民办"),
    ("理工类", "理工类"),
    ("综合类", "综合类"),
    ("师范类", "师范类"),
    ("财经类", "财经类"),
    ("医药类", "医药类"),
    ("农林类", "农林类"),
    ("政法类", "政法类"),
    ("艺术类", "艺术类"),
)

# 可能与其他常见词冲突的二字简称，仅在前后不是汉字实体名组成部分时展开。
SHORT_GUARDED_ALIASES = {
    "北大",
    "南大",
    "中大",
    "东大",
    "山大",
    "海大",
    "湖大",
    "川大",
    "吉大",
    "人大",
    "天大",
    "重大",
    "交大",
    "科大",
    "华工",
    "南邮",
    "大工",
    "中南",
}

# 避免“重大意义”“重点大学”“人大代表”等日常词被误展成高校名。
NON_UNIVERSITY_COMPOUNDS = (
    "重大意义",
    "重大成果",
    "重大项目",
    "重大突破",
    "重大影响",
    "重大历史",
    "重大事件",
    "人大代表",
    "人民代表大会",
    "中南地区",
    "华东地区",
    "西南地区",
    "西北地区",
    "东北地区",
    "华北地区",
    "华南地区",
    "华中地区",
    "东南地区",
    "中大型",
    "特大型",
)


def normalize_province_names(query: str) -> str:
    text = query
    for full, short in sorted(PROVINCE_FULL_TO_SHORT.items(), key=lambda kv: -len(kv[0])):
        if full in text:
            text = text.replace(full, short)
    return text


def extract_honors(query: str) -> list[str]:
    found: list[str] = []
    # 避免“本科批”“本科一批”“专科批”把批次词误判成办学层次过滤。
    cleaned = re.sub(r"(?:本科|专科)(?:提前|第一|第二|一|二|三|普通)?批[A-Za-z段]?", " ", query)
    for token, canonical in HONOR_SYNONYMS:
        if token in cleaned and canonical not in found:
            found.append(canonical)
    return found


def expand_university_aliases(query: str, explicit_names: list[str]) -> tuple[str, list[dict[str, str]]]:
    """保护已完整出现的校名和常见非校名词组后，展开高校简称。"""
    expanded = normalize_province_names(query)
    protected: dict[str, str] = {}
    idx = 0
    for name in sorted(set(explicit_names), key=len, reverse=True):
        if name and name in expanded:
            marker = f"__PROTECTED_{idx}__"
            expanded = expanded.replace(name, marker)
            protected[marker] = name
            idx += 1
    for phrase in NON_UNIVERSITY_COMPOUNDS:
        if phrase in expanded:
            marker = f"__PROTECTED_{idx}__"
            expanded = expanded.replace(phrase, marker)
            protected[marker] = phrase
            idx += 1
    applied: list[dict[str, str]] = []
    for alias, full_name in sorted(UNIVERSITY_ALIASES.items(), key=lambda kv: -len(kv[0])):
        if full_name in expanded or alias not in expanded:
            continue
        if alias in SHORT_GUARDED_ALIASES:
            # 完整校名与常见非校名词组已提前保护；此处防止简称嵌在另一未知中文词中间，
            # 允许位于句首、自然边界或完整提问动词之后，且后面不紧跟“学”字。
            boundary_ok = re.compile(
                rf"""(^|(?:先说|说说|讲讲|聊聊|了解|关于)|[\s“「『"‘，,。？！?、：:与和及跟对比查问看介绍的在向给让把将])"""
                rf"{re.escape(alias)}(?!学)"
            )
            expanded, count = boundary_ok.subn(lambda match, name=full_name: match[1] + name, expanded)
            if not count:
                continue
        else:
            expanded = expanded.replace(alias, full_name)
        applied.append({"alias": alias, "canonical": full_name})
    for marker, original in protected.items():
        expanded = expanded.replace(marker, original)
    return expanded, applied
