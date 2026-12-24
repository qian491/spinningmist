"""Parse author-supplied relationship delta matrices (CSV / TSV / JSON) for generation guidance."""

from __future__ import annotations

import json
import re
from typing import Any

_DIM_ALIASES = {
    "信任": "trust", "信": "trust", "trust": "trust",
    "好感": "affinity", "亲近": "affinity", "亲": "affinity", "affinity": "affinity",
    "张力": "tension", "对抗": "tension", "张": "tension", "tension": "tension",
}
_DIM_ORDER = ("trust", "affinity", "tension")


def _dim_key(token: str) -> str | None:
    return _DIM_ALIASES.get(str(token).strip().lower()) or _DIM_ALIASES.get(str(token).strip())


def _number(text: str, where: str) -> int:
    text = str(text).strip().replace("＋", "+").replace("－", "-").replace("−", "-")
    if text in ("", "-", "—", "0", "0.0", "不变", "无"):
        return 0
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{where}：无法解析数值 {text!r}") from exc
    if not value.is_integer():
        raise ValueError(f"{where}：变化量必须是整数（{text!r}）")
    if abs(value) > 100:
        raise ValueError(f"{where}：变化量必须在 -100 到 100 之间")
    return int(value)


def _parse_cell(cell: str, hint_dim: str | None, where: str) -> dict[str, int]:
    text = str(cell or "").strip()
    if text in ("", "-", "—", "0", "不变", "无", "／", "/"):
        return {}
    labeled = re.findall(r"(信任|好感|亲近|张力|对抗|信|亲|张|trust|affinity|tension)\s*[:：=]?\s*([+＋\-－−]?\d+(?:\.\d+)?)", text, flags=re.IGNORECASE)
    if labeled:
        result: dict[str, int] = {}
        for label, value in labeled:
            dim = _dim_key(label)
            if dim is None:
                continue
            number = _number(value, f"{where}（{label}）")
            if number:
                result[dim] = result.get(dim, 0) + number
        return result
    numbers = re.findall(r"[+＋\-－−]?\d+(?:\.\d+)?", text.replace(" ", ""))
    if len(numbers) == 3:
        result = {}
        for dim, raw in zip(_DIM_ORDER, numbers):
            number = _number(raw, where)
            if number:
                result[dim] = number
        return result
    if len(numbers) == 1 and hint_dim:
        number = _number(numbers[0], where)
        return {hint_dim: number} if number else {}
    if len(numbers) == 1 and numbers[0].startswith(("+", "-", "＋", "－", "−")):
        raise ValueError(f"{where}：单元格只有一个数值 {text!r}，请使用三值（信任/好感/张力，例如 +10/-5/+8），或在矩阵前加一行“# 维度：信任”来导入单维矩阵")
    raise ValueError(f"{where}：无法识别单元格 {text!r}。请用三值格式“信任/好感/张力”（例如 +10/-5/+8），或带标签格式“信任+10 好感-5 张力+8”")


def _split_lines(text: str) -> list[str]:
    return [line.rstrip() for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def _split_row(line: str, delimiter: str | None) -> list[str]:
    if delimiter:
        return [part.strip() for part in line.split(delimiter)]
    if "\t" in line:
        return [part.strip() for part in line.split("\t")]
    if "," in line or "，" in line:
        return [part.strip() for part in re.split(r"[,，]", line)]
    if "  " in line:
        return [part.strip() for part in re.split(r"\s{2,}", line.strip())]
    return [part.strip() for part in re.split(r"\s+", line.strip())]


def _from_json_object(payload: Any, characters: list[str]) -> dict[str, dict[str, int]]:
    if not isinstance(payload, dict):
        return {}
    # Pair-dict form: {"林雾|沈砚": {"trust": 10, ...}}
    if not any(key in payload for key in ("matrix", "values", "characters")):
        return payload
    names = [str(name) for name in (payload.get("characters") or [])]
    matrix = payload.get("matrix", payload.get("values"))
    if not names or not isinstance(matrix, list):
        raise ValueError("JSON 矩阵需要 characters 列表与 matrix 二维数组")
    hint = _dim_key(str(payload.get("dimension") or ""))
    rows: list[tuple[str, list[str]]] = []
    for index, row in enumerate(matrix):
        if not isinstance(row, list):
            raise ValueError("matrix 每一行应该是数组")
        if len(row) != len(names):
            raise ValueError(f"matrix 第 {index + 1} 行应有 {len(names)} 列")
        rows.append((names[index] if index < len(names) else str(index), [json.dumps(cell, ensure_ascii=False) if isinstance(cell, dict) else str(cell) for cell in row]))
    result: dict[str, dict[str, int]] = {}
    for i, a in enumerate(names):
        for j in range(i + 1, len(names)):
            b = names[j]
            raw_cell = matrix[i][j]
            if isinstance(raw_cell, dict):
                values = {dim: _number(raw_cell.get(dim, 0), f"{a}→{b}.{dim}") for dim in _DIM_ORDER if raw_cell.get(dim) not in (None, "")}
            else:
                values = _parse_cell(str(raw_cell), hint, f"{a}→{b}")
                if not values and j < len(matrix) and i < len(matrix[j]):
                    values = _parse_cell(str(matrix[j][i]), hint, f"{b}→{a}")
            if values:
                result[f"{a}|{b}"] = values
    return result


def parse_relation_matrix(raw: Any, characters: list[str]) -> dict[str, dict[str, int]]:
    """Parse a relationship delta matrix.

    Supported inputs:
    - JSON pair dict or JSON matrix object (see _from_json_object).
    - Square matrix (header row = character names; upper triangle read once; cells are
      "+10/-5/+8", "信任+10 好感-5 张力+8", or single numbers with a "# 维度：信任" hint).
    - Long CSV/TSV: `from,to,trust,affinity,tension` or `from,to,dimension,delta`.
    """
    if isinstance(raw, dict):
        return _from_json_object(raw, characters)
    text = str(raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("矩阵 JSON 解析失败：" + str(exc)) from exc
        return _from_json_object(payload, characters)
    names = [str(name) for name in characters]
    name_set = set(names)
    lines_in = _split_lines(text)
    hint_dim: str | None = None
    data_lines: list[str] = []
    for line in lines_in:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("#", "//")):
            comment = stripped.lstrip("#/").strip()
            for token in re.split(r"[\s:：]+", comment):
                if _dim_key(token):
                    hint_dim = _dim_key(token)
                    break
            continue
        data_lines.append(stripped)
    if not data_lines:
        return {}
    delimiter: str | None = None
    if any("\t" in line for line in data_lines):
        delimiter = "\t"
    elif any("," in line or "，" in line for line in data_lines):
        delimiter = "，"
        rows = None
    # Determine whether comma or Chinese comma is used (normalize when splitting).
    rows = []
    first = data_lines[0]
    if delimiter == "\t":
        rows = [line.split("\t") for line in data_lines]
    elif "," in first or "，" in first:
        rows = [re.split(r"[,，]", line) for line in data_lines]
    else:
        rows = [_split_row(line, None) for line in data_lines]
    rows = [[cell.strip() for cell in row] for row in rows]
    # Long format: header or data with from/to columns.
    head = [cell.lower() for cell in rows[0]]
    is_long_header = len(rows[0]) >= 4 and (("from" in head and "to" in head) or ("a" in head and "b" in head) or ("角色" in rows[0][0] and ("信任" in "".join(rows[0]) or "trust" in "".join(head))))
    long_rows = rows[1:] if is_long_header else rows
    if long_rows and all(len(row) >= 4 for row in long_rows) and (len(rows[0]) >= 4 and not all(cell in name_set for cell in rows[0][1:] if cell)):
        result: dict[str, dict[str, int]] = {}
        for index, row in enumerate(long_rows):
            where = f"第 {index + 1} 行"
            a, b = row[0].strip(), row[1].strip()
            if a not in name_set or b not in name_set:
                raise ValueError(f"{where}：未知角色 {a!r} 或 {b!r}；可用角色：" + "、".join(names))
            if a == b:
                continue
            if len(row) >= 5:
                dims = {}
                for dim, raw_value in zip(_DIM_ORDER, row[2:5]):
                    number = _number(raw_value, f"{where}·{dim}")
                    if number:
                        dims[dim] = number
            else:
                dim = _dim_key(row[2]) or _dim_key(row[2].strip("：:"))
                if dim is None:
                    dims = _parse_cell(row[2], hint_dim, where)
                else:
                    number = _number(row[3], f"{where}·{dim}")
                    dims = {dim: number} if number else {}
            if dims:
                key = f"{a}|{b}"
                result.setdefault(key, {})
                for dim, value in dims.items():
                    result[key][dim] = result[key].get(dim, 0) + value
        return result
    # Square matrix: header row contains character names (first cell is a label such as 角色).
    header = rows[0]
    col_names = header[1:]
    if col_names and all(cell in name_set for cell in col_names) and len(col_names) >= 2:
        row_map: dict[str, list[str]] = {}
        for row in rows[1:]:
            if not row:
                continue
            row_name = row[0].strip()
            if row_name not in name_set:
                raise ValueError(f"矩阵行名 {row_name!r} 不是角色名；可用角色：" + "、".join(names))
            cells = row[1:] + [""] * max(0, len(col_names) - len(row[1:]))
            row_map[row_name] = cells
        result = {}
        for i, a in enumerate(col_names):
            for j in range(i + 1, len(col_names)):
                b = col_names[j]
                upper = row_map.get(a, [""] * len(col_names))[j]
                lower = row_map.get(b, [""] * len(col_names))[i]
                dims = _parse_cell(upper, hint_dim, f"{a}→{b}")
                if not dims:
                    dims = _parse_cell(lower, hint_dim, f"{b}→{a}")
                if dims:
                    result[f"{a}|{b}"] = dims
        return result
    raise ValueError(
        "无法识别矩阵格式。请使用：1) 方阵（表头为角色名，单元格 +10/-5/+8 或“信任+10 好感-5 张力+8”，读取上三角）；"
        "2) 长表（from,to,trust,affinity,tension）；3) JSON 矩阵对象。示例见导入窗口。"
    )


def matrix_template(characters: list[str]) -> str:
    names = [str(name) for name in characters]
    lines = ["# 剧情分叉/下一章关系变化矩阵：单元格 = 信任/好感/张力（正=增加，负=减少；0=不变）",
             "# 只需填写上三角（行角色 → 列角色）；对角线填 0；下三角留空即可",
             "角色," + ",".join(names)]
    for i, a in enumerate(names):
        cells = []
        for j, b in enumerate(names):
            if i == j:
                cells.append("0")
            elif j > i:
                cells.append("+10/0/+5")
            else:
                cells.append("")
        lines.append(a + "," + ",".join(cells))
    return "\n".join(lines)
