"""结果电文格式：正则命名组 / 占位符模板、预设与字段映射。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

PRESET_PROTOCOL_ON = (
    r"(?P<SampleId>.{15}) (?P<SampleType>.{20}) Chan=(?P<Channel>.{8}) "
    r"(?P<Time>.{5}) (?P<Date>.{9})\r\n"
    r"Oxygen=(?P<Oxygen>.{9})%;\r\n"
    r"Nitrog=(?P<Nitrogen>.{9})%\r\n"
    r"(?P<Calibration>.*)"
)
PRESET_PROTOCOL_CS = (
    r"(?P<SampleId>.{15}) (?P<SampleType>.{20}) Chan=(?P<Channel>.{8}) "
    r"(?P<Time>.{5}) (?P<Date>.{9})\r\n"
    r"Carbon=(?P<Carbon>.{9})%;\r\n"
    r"Sulfur=(?P<Sulfur>.{9})%\r\n"
    r"(?P<Calibration>.*)"
)
PRESET_PROTOCOL_ONH = (
    r"(?P<SampleId>.{15}) (?P<SampleType>.{20}) Chan=(?P<Channel>.{8}) "
    r"(?P<Time>.{5}) (?P<Date>.{9})\r\n"
    r"Oxygen=(?P<Oxygen>.{9})%;\r\n"
    r"Nitrog=(?P<Nitrogen>.{9})%;\r\n"
    r"Hydrog=(?P<Hydrogen>.{9})%\r\n"
    r"(?P<Calibration>.*)"
)
PRESET_COMPAC_CSV = (
    r"(?P<SampleId>[^,]*),(?P<SampleType>[^,]*),(?P<Operator>[^,]*),"
    r"(?P<Method>[^,]*),(?P<AnalysisDate>[^,]*),"
    r"Oxygen,(?P<Oxygen>[^,]*),Nitrogen,(?P<Nitrogen>[^,]*),"
    r"Hydrogen,(?P<Hydrogen>[^,]*),"
)

PRESETS: Dict[str, Tuple[str, str]] = {
    "protocol_on": ("regex", PRESET_PROTOCOL_ON),
    "protocol_cs": ("regex", PRESET_PROTOCOL_CS),
    "protocol_onh": ("regex", PRESET_PROTOCOL_ONH),
    "compac_csv": ("regex", PRESET_COMPAC_CSV),
}

DEFAULT_FIELD_MAP: Dict[str, str] = {
    "SampleId": "Name",
    "SampleType": "Description",
    "Channel": "Method",
    "Operator": "Operator",
    "Method": "Method",
    "AnalysisDate": "AnalysisDate",
    "SampleMass": "Sample Mass",
    "Oxygen": "Oxygen",
    "Nitrogen": "Nitrogen",
    "Hydrogen": "Hydrogen",
    "Carbon": "Carbon",
    "Sulfur": "Sulfur",
    "Calibration": "Calibration",
}

_NAMED_GROUP_RE = re.compile(r"\(\?P<([A-Za-z_][A-Za-z0-9_]*)>")
_PLACEHOLDER_RE = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)(?::(\d+))?%")
_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def resolve_format(preset: str, custom: str, kind: str) -> Tuple[str, str]:
    custom_s = (custom or "").strip()
    kind_s = (kind or "").strip().lower()
    if custom_s:
        if kind_s in ("regex", "template"):
            return kind_s, custom_s
        if "(?P<" in custom_s:
            return "regex", custom_s
        return "template", custom_s
    preset_s = (preset or "protocol_on").strip() or "protocol_on"
    if preset_s in PRESETS:
        return PRESETS[preset_s]
    return PRESETS["protocol_on"]


def parse_field_map(raw: Any) -> Dict[str, str]:
    out = dict(DEFAULT_FIELD_MAP)
    data: Any = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return out
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return out
    if isinstance(data, dict):
        for k, v in data.items():
            key = str(k).strip()
            if key:
                out[key] = str(v).strip()
    return out


def _pad(value: str, width: Optional[int]) -> str:
    text = value if value is not None else ""
    if width is None:
        return text
    if len(text) > width:
        return text[:width]
    return text + (" " * (width - len(text)))


def _unescape_literal(text: str) -> str:
    out: List[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            mapping = {"r": "\r", "n": "\n", "t": "\t", "\\": "\\"}
            out.append(mapping.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _group_width(inner: str) -> Optional[int]:
    s = (inner or "").strip()
    m = re.fullmatch(r"\.\{(\d+)\}", s)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"\.\{(\d+),(\d+)\}", s)
    if m and m.group(1) == m.group(2):
        return int(m.group(1))
    m = re.fullmatch(r"\[[^\]]+\]\{(\d+)\}", s)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"\[[^\]]+\]", s)
    if m:
        return 1
    return None


def _extract_named_group(pattern: str, start: int) -> Tuple[str, str, int]:
    """从 ``(?P<Name>`` 起解析命名组，返回 (name, inner, next_index)。"""
    m = _NAMED_GROUP_RE.match(pattern, start)
    if not m:
        raise ValueError("named group")
    name = m.group(1)
    i = m.end()
    depth = 1
    inner_start = i
    while i < len(pattern) and depth:
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return name, pattern[inner_start:i], i + 1
        i += 1
    raise ValueError(f"unclosed group {name}")


def render_regex(pattern: str, fields: Mapping[str, str]) -> str:
    parts: List[str] = []
    i = 0
    n = len(pattern)
    lit_start = 0
    while i < n:
        if pattern.startswith("(?P<", i):
            if i > lit_start:
                parts.append(_unescape_literal(pattern[lit_start:i]))
            name, inner, nxt = _extract_named_group(pattern, i)
            width = _group_width(inner)
            raw = str(fields.get(name, "") or "")
            parts.append(_pad(raw, width))
            i = nxt
            lit_start = i
            continue
        i += 1
    if lit_start < n:
        parts.append(_unescape_literal(pattern[lit_start:]))
    return "".join(parts)


def render_template(template: str, fields: Mapping[str, str]) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        width = int(m.group(2)) if m.group(2) else None
        return _pad(str(fields.get(name, "") or ""), width)

    text = _PLACEHOLDER_RE.sub(repl, template)
    return text.replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t")


def render_format(kind: str, spec: str, fields: Mapping[str, str]) -> str:
    if (kind or "").strip().lower() == "template":
        return render_template(spec, fields)
    return render_regex(spec, fields)


def validate_format(kind: str, spec: str, data: str) -> Tuple[bool, str]:
    if (kind or "").strip().lower() == "template":
        return True, ""
    try:
        ok = re.fullmatch(spec, data, flags=re.DOTALL) is not None
    except re.error as e:
        return False, f"regex:{e}"
    if not ok:
        return False, "format_mismatch"
    return True, ""


def format_analysis_datetime(raw: str) -> Tuple[str, str, str]:
    """返回 (HH:MM, DD-MMM-YY, 原始或规范化日期时间)。"""
    text = (raw or "").strip()
    if not text:
        return "", "", ""
    candidates = [
        "%m/%d/%Y %I:%M:%S %p",
        "%m/%d/%Y %I:%M %p",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%b-%y %H:%M",
        "%d-%b-%Y %H:%M",
    ]
    dt: Optional[datetime] = None
    for fmt in candidates:
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        try:
            dt = datetime.fromisoformat(text.replace("Z", ""))
        except ValueError:
            return "", "", text
    time_s = dt.strftime("%H:%M")
    date_s = f"{dt.day:02d}-{_MONTHS[dt.month - 1]}-{dt.strftime('%y')}"
    return time_s, date_s, dt.strftime("%Y-%m-%d %H:%M:%S")


def lookup_xml_field(xml_fields: Mapping[str, str], source: str) -> str:
    if not source:
        return ""
    if source in xml_fields and str(xml_fields[source]).strip():
        return str(xml_fields[source]).strip()
    # 平均值字段：Oxygen ↔ OxygenAvg
    if source + "Avg" in xml_fields:
        return str(xml_fields[source + "Avg"]).strip()
    if source.endswith("Avg") and source[: -3] in xml_fields:
        return str(xml_fields[source[: -3]]).strip()
    lower = {k.lower().replace(" ", ""): v for k, v in xml_fields.items()}
    key = source.lower().replace(" ", "")
    if key in lower:
        return str(lower[key]).strip()
    if key == "samplemass" and "mass" in lower:
        return str(lower["mass"]).strip()
    return ""


def build_output_fields(
    xml_fields: Mapping[str, str],
    field_map: Mapping[str, str],
    *,
    echo_sample_id: str = "",
    echo_sample_type: str = "",
) -> Dict[str, str]:
    out: Dict[str, str] = {}
    names = set(field_map) | set(DEFAULT_FIELD_MAP) | set(xml_fields)
    for name in names:
        source = field_map.get(name, name)
        out[name] = lookup_xml_field(xml_fields, source)
    if echo_sample_id:
        out["SampleId"] = echo_sample_id
    elif not out.get("SampleId"):
        out["SampleId"] = lookup_xml_field(xml_fields, "Name")
    if echo_sample_type:
        out["SampleType"] = echo_sample_type
    elif not out.get("SampleType"):
        out["SampleType"] = lookup_xml_field(xml_fields, "Description")
    if not out.get("Channel"):
        out["Channel"] = lookup_xml_field(xml_fields, field_map.get("Channel", "Method"))
    analysis_raw = (
        lookup_xml_field(xml_fields, "AnalysisDate")
        or " ".join(
            x
            for x in (
                lookup_xml_field(xml_fields, "Date"),
                lookup_xml_field(xml_fields, "Time"),
            )
            if x
        )
    )
    time_s, date_s, norm = format_analysis_datetime(analysis_raw)
    if time_s:
        out["Time"] = time_s
    if date_s:
        out["Date"] = date_s
    if norm and not out.get("AnalysisDate"):
        out["AnalysisDate"] = norm
    elif analysis_raw and not out.get("AnalysisDate"):
        out["AnalysisDate"] = analysis_raw
    for elem in ("Oxygen", "Nitrogen", "Hydrogen", "Carbon", "Sulfur"):
        if not out.get(elem):
            out[elem] = lookup_xml_field(xml_fields, elem)
    return out
