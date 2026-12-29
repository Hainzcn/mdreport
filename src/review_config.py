"""Review preferences shared by the CLI and the optional rendering pipeline."""
import math
from copy import deepcopy


DEFAULTS = {
    "quality": "auto", "pages_per_sheet": 8, "page_number_corner": "left",
    "whitespace": dict(enabled=True, bottom_blank_ratio=0.55, figure_bottom_blank_ratio=0.25, severe_blank_ratio=0.75,
                       last_page_blank_ratio=0.75, check_first_page=True, check_single_page=False,
                       ignore_cover=True, ignore_toc=True, downgrade_explicit_breaks=True),
    "equations": dict(center_offset_pt=5, right_offset_pt=3, min_gap_pt=5),
    "overflow": dict(text_pt=4, libreoffice_text_pt=6, object_pt=2),
    "table": dict(enabled=True, warning_lines=2, severe_lines=3, severe_wrapped_cells=3, ignore_manual_breaks=True,
                  relax_two_line_prose=True),
    "optimization": dict(max_change_ratio=.25, max_trials=5, safety_pt=8),
    "severity": {},
}
LAYOUT_WARNINGS = {"W301", "W303", "W305", "W306", "W307", "W308", "W309", "W310",
                   "W311", "W312", "W314", "W315", "W317", "W318", "W319", "W320", "W321", "W322", "W323",
                   "W511", "W512", "W513", "W514"}


def merge(base, overrides):
    """Only the review subtree has nested, independently inheritable settings."""
    if not isinstance(overrides, dict):
        raise ValueError("review 请填写键值映射")
    result = deepcopy(base)
    for name, value in overrides.items():
        if name not in DEFAULTS:
            raise ValueError(f"未知配置 review.{name}")
        if isinstance(DEFAULTS[name], dict):
            if not isinstance(value, dict):
                raise ValueError(f"review.{name} 请填写键值映射")
            result.setdefault(name, {}).update(value)
        else:
            result[name] = value
    return result


def resolve(*layers):
    settings = deepcopy(DEFAULTS)
    for layer in layers:
        settings = merge(settings, layer)
    # Older explicit thresholds covered all objects and both renderers.
    for group, old, new in (("whitespace", "bottom_blank_ratio", "figure_bottom_blank_ratio"),
                            ("overflow", "text_pt", "libreoffice_text_pt")):
        for layer in reversed(layers):
            if new in layer.get(group, {}):
                break
            if old in layer.get(group, {}):
                settings[group][new] = settings[group][old]
                break
    if type(settings["pages_per_sheet"]) is not int or not 1 <= settings["pages_per_sheet"] <= 8:
        raise ValueError("review.pages_per_sheet 请填写 1 至 8 之间的整数")
    if settings["page_number_corner"] not in ("left", "right"):
        raise ValueError("review.page_number_corner 请填写 left 或 right")
    if settings["quality"] not in ("auto", "low", "standard", "high"):
        raise ValueError("review.quality 请填写 auto、low、standard 或 high")
    for group in ("whitespace", "equations", "overflow", "table", "optimization"):
        for key, value in settings[group].items():
            path = f"review.{group}.{key}"
            if key not in DEFAULTS[group]:
                raise ValueError(f"未知配置 {path}")
            if isinstance(DEFAULTS[group][key], bool):
                if type(value) is not bool:
                    raise ValueError(f"{path} 请填写 true 或 false")
            elif group == "table" or key == "max_trials":
                if type(value) is not int or value < 1:
                    raise ValueError(f"{path} 请填写正整数")
            elif key.endswith("_ratio"):
                if type(value) not in (int, float) or not 0 <= value <= 1:
                    raise ValueError(f"{path} 请填写 0 至 1 的比例")
            elif type(value) not in (int, float) or not 0 <= value < math.inf:
                raise ValueError(f"{path} 请填写非负的磅数")
    t = settings["table"]
    if not any("severe_lines" in layer.get("table", {}) for layer in layers):
        t["severe_lines"] = max(t["severe_lines"], t["warning_lines"]+1)
    if not 2 <= t["warning_lines"] < t["severe_lines"]:
        raise ValueError("review.table 要求 2 ≤ warning_lines < severe_lines")
    space = settings["whitespace"]
    if space["severe_blank_ratio"] < space["bottom_blank_ratio"]:
        raise ValueError("review.whitespace.severe_blank_ratio 不能低于 bottom_blank_ratio")
    for code, level in settings["severity"].items():
        if code not in LAYOUT_WARNINGS:
            raise ValueError(f"review.severity 不支持 {code}，仅可调整版式告警")
        if level is False:  # PyYAML interprets unquoted off as false.
            settings["severity"][code] = "off"
        elif level not in ("off", "info", "warning", "default"):
            raise ValueError(f"review.severity.{code} 请填写 off、info、warning 或 default")
    return settings


def level(layout, code, original=None):
    override = layout.get("review_settings", {}).get("severity", {}).get(code, "default")
    return original if override == "default" else override
