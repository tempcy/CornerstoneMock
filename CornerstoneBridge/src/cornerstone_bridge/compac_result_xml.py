"""解析仪器传送的 SampleSet XML（属性式与内文式）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

_UNIT_RE = re.compile(r"\s*%+\s*$")
_AVG_SUFFIX = "Avg"
_REP_TAGS = frozenset({"Sample", "SampleRep", "Replicate", "Rep", "SampleReplicate"})
_SET_SKIP = _REP_TAGS | {"SampleSet"}
_CONC_SUFFIX = "Concentration"
_STATE_KEY = "_IncludeState"
_TEXT_KEYS = frozenset({"Name", "Description", "Method", "Operator", "Comments", _STATE_KEY})


@dataclass
class ResultRecord:
    """一条待转发结果：字段名 → 文本。"""

    fields: Dict[str, str] = field(default_factory=dict)
    kind: str = "set"  # set | replicate


@dataclass
class ParsedSampleSet:
    set_fields: Dict[str, str] = field(default_factory=dict)
    averages: Dict[str, str] = field(default_factory=dict)
    replicates: List[Dict[str, str]] = field(default_factory=list)


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def strip_units(value: str) -> str:
    text = (value or "").strip()
    text = _UNIT_RE.sub("", text).strip()
    return text


def _element_value(el: ET.Element) -> str:
    raw = (el.attrib.get("Value") or el.attrib.get("value") or "").strip()
    if raw:
        return raw
    return (el.text or "").strip()


def _collect_fields(el: ET.Element, *, skip_children: bool = False) -> Dict[str, str]:
    out: Dict[str, str] = {}
    name = _local(el.tag)
    val = _element_value(el)
    if val and name not in _SET_SKIP:
        out[name] = val
    if skip_children:
        return out
    for child in list(el):
        cname = _local(child.tag)
        if cname in _REP_TAGS:
            continue
        cval = _element_value(child)
        if cval:
            out[cname] = cval
        for g in list(child):
            gname = _local(g.tag)
            if gname in _REP_TAGS:
                continue
            gval = _element_value(g)
            if gval and gname not in out:
                out[gname] = gval
    return out


def _classify_state(name: str, label: str, value: str) -> Optional[str]:
    """返回 included / excluded；不是状态字段时返回 None。

    中文界面显示为「已包括 / 已排除」，样例中也可能只写「包括」。
    """
    key = (name or "").lower()
    lab = (label or "").lower()
    val = (value or "").strip().lower()
    is_bool_field = key in ("isexcluded", "excluded")
    is_state = is_bool_field or (
        ("exclu" in key or "exclu" in lab) and ("inclu" in key or "inclu" in lab or "state" in key)
    )
    if not is_state:
        return None
    # 中文状态值优先按精确值判断，避免「未排除」误判为排除。
    if val in ("未排除",):
        return "included"
    if val in ("未包括", "未包含"):
        return "excluded"
    if val in ("已排除", "排除"):
        return "excluded"
    if val in ("已包括", "包括", "已包含", "包含"):
        return "included"
    if is_bool_field:
        if val in ("true", "1", "yes", "y"):
            return "excluded"
        if val in ("false", "0", "no", "n"):
            return "included"
        return None
    if "exclu" in val or ("排除" in val and "未排除" not in val):
        return "excluded"
    if "inclu" in val or "包括" in val or "包含" in val:
        return "included"
    return None


def _replicate_state(el: ET.Element) -> str:
    """单点包括/排除状态；无法识别时视为 included。"""
    for k, v in el.attrib.items():
        st = _classify_state(k, "", v)
        if st:
            return st
    for child in el.iter():
        if child is el:
            continue
        st = _classify_state(
            _local(child.tag),
            child.attrib.get("Label") or child.attrib.get("label") or "",
            _element_value(child),
        )
        if st:
            return st
    return "included"


def _find_sample_sets(root: ET.Element) -> List[ET.Element]:
    if _local(root.tag) == "SampleSet":
        return [root]
    found = [el for el in root.iter() if _local(el.tag) == "SampleSet"]
    return found


def parse_sample_set_xml(xml_text: str) -> Tuple[Optional[ParsedSampleSet], Optional[str]]:
    text = (xml_text or "").strip()
    if not text:
        return None, "empty"
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return None, f"xml:{e}"
    sets = _find_sample_sets(root)
    if not sets:
        return None, "no_sampleset"
    node = sets[0]
    parsed = ParsedSampleSet()
    parsed.set_fields = _collect_fields(node)
    for key, val in list(parsed.set_fields.items()):
        if key.endswith(_AVG_SUFFIX) and len(key) > len(_AVG_SUFFIX):
            parsed.averages[key[: -len(_AVG_SUFFIX)]] = strip_units(val)
            parsed.set_fields[key] = strip_units(val)
        else:
            parsed.set_fields[key] = strip_units(val) if key.endswith(_AVG_SUFFIX) else val.strip()
    rep_nodes = [c for c in list(node) if _local(c.tag) in _REP_TAGS]
    for wrapper in list(node):
        if _local(wrapper.tag) in ("Replicates", "Reps", "Samples"):
            rep_nodes.extend(c for c in list(wrapper) if _local(c.tag) in _REP_TAGS)
    for child in rep_nodes:
        rep = _collect_fields(child)
        cleaned: Dict[str, str] = {}
        for k, v in rep.items():
            cleaned[k] = v.strip() if k in _TEXT_KEYS else strip_units(v)
        for k in list(cleaned):
            elem = k[: -len(_CONC_SUFFIX)]
            if k.endswith(_CONC_SUFFIX) and elem and not cleaned.get(elem):
                cleaned[elem] = cleaned[k]
        if cleaned:
            cleaned[_STATE_KEY] = _replicate_state(child)
            parsed.replicates.append(cleaned)
    return parsed, None


def is_replicate_included(rep: Dict[str, str]) -> bool:
    return (rep.get(_STATE_KEY) or "included") != "excluded"


def select_result_records(
    parsed: ParsedSampleSet,
    *,
    both_mode: str = "average",
) -> List[ResultRecord]:
    """只有均值发均值；只有重复发重复；两者都有时由 both_mode 决定。

    ``smart_split``：只发包括状态的单点，超过 2 个时取最后 2 个，各发一条；只有一个可用单点（或只有均值）时，
    把它当作最终结果复制成两条，供只认单点的 LIMS 取两点平均。
    """
    mode = (both_mode or "average").strip().lower()
    if mode == "smart_split":
        return _smart_split_records(parsed)
    has_avg = bool(parsed.averages)
    has_rep = bool(parsed.replicates)
    records: List[ResultRecord] = []
    if has_avg and has_rep:
        use_avg = mode != "replicates"
    elif has_avg:
        use_avg = True
    elif has_rep:
        use_avg = False
    else:
        use_avg = True

    if use_avg:
        fields = dict(parsed.set_fields)
        for elem, val in parsed.averages.items():
            fields[elem] = val
            fields[elem + _AVG_SUFFIX] = val
        records.append(ResultRecord(fields=fields, kind="average" if has_avg else "set"))
        return records

    for rep in parsed.replicates:
        fields = dict(parsed.set_fields)
        fields.update(rep)
        for elem, val in parsed.averages.items():
            fields.setdefault(elem + _AVG_SUFFIX, val)
        records.append(ResultRecord(fields=fields, kind="replicate"))
    return records


def select_records_only(
    parsed: ParsedSampleSet,
    *,
    record_mode: str = "average",
    include_excluded: bool = False,
) -> List[ResultRecord]:
    """严格只取一类结果：``average`` 只取均值，``replicates`` 只取单点；XML 中没有该类时返回空。"""
    mode = (record_mode or "average").strip().lower()
    if mode == "replicates":
        reps = [r for r in parsed.replicates if include_excluded or is_replicate_included(r)]
        return [_rep_record(parsed, r, "replicate") for r in reps]
    if not parsed.averages:
        return []
    fields = dict(parsed.set_fields)
    for elem, val in parsed.averages.items():
        fields[elem] = val
        fields[elem + _AVG_SUFFIX] = val
    return [ResultRecord(fields=fields, kind="average")]


def _rep_record(parsed: ParsedSampleSet, rep: Dict[str, str], kind: str) -> ResultRecord:
    fields = dict(parsed.set_fields)
    fields.update({k: v for k, v in rep.items() if k != _STATE_KEY})
    for elem, val in parsed.averages.items():
        fields.setdefault(elem + _AVG_SUFFIX, val)
    return ResultRecord(fields=fields, kind=kind)


def _smart_split_records(parsed: ParsedSampleSet) -> List[ResultRecord]:
    included = [r for r in parsed.replicates if is_replicate_included(r)]
    if len(included) >= 2:
        return [_rep_record(parsed, r, "replicate") for r in included[-2:]]
    if len(included) == 1:
        rec = _rep_record(parsed, included[0], "split")
        return [rec, ResultRecord(fields=dict(rec.fields), kind="split")]
    if parsed.averages:
        fields = dict(parsed.set_fields)
        for elem, val in parsed.averages.items():
            fields[elem] = val
            fields[elem + _AVG_SUFFIX] = val
        return [
            ResultRecord(fields=dict(fields), kind="split"),
            ResultRecord(fields=dict(fields), kind="split"),
        ]
    return []


def extract_sample_set_xml(buffer: str) -> Tuple[List[str], str]:
    """从 TCP 文本缓冲中抽出完整 SampleSet 文档，返回 (文档列表, 剩余缓冲)。"""
    docs: List[str] = []
    rest = buffer or ""
    start_token = "<SampleSet"
    end_token = "</SampleSet>"
    while True:
        start = rest.find(start_token)
        if start < 0:
            if len(rest) > 65536:
                rest = rest[-1024:]
            break
        end = rest.find(end_token, start)
        if end < 0:
            rest = rest[start:]
            if len(rest) > 131072:
                rest = ""
            break
        end += len(end_token)
        docs.append(rest[start:end])
        rest = rest[end:]
    return docs, rest
