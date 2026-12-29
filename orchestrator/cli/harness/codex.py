"""Wire Codex: ``[mcp_servers.imladris]`` in ``~/.codex/config.toml``.

No stdlib TOML *writer* exists, and a general re-serialiser would risk mangling
unrelated Codex settings. So this splices only our own table textually: every other
byte of the file is preserved verbatim.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from orchestrator.cli.harness.common import (
    MCP_COMMAND,
    backup,
    resolve_harness_config_value,
)
from orchestrator.settings import expand_user_path

_HEADER = "[mcp_servers.imladris]"
_TOOL_OUTPUT_TOKEN_LIMIT = "tool_output_token_limit"
_IMLADRIS_PATH = ("mcp_servers", "imladris")


@dataclass
class _ScanState:
    in_multiline: str | None = None
    array_depth: int = 0
    inline_table_depth: int = 0

    def at_statement_start(self) -> bool:
        return self.in_multiline is None and self.array_depth == 0 and self.inline_table_depth == 0


@dataclass
class _TomlStatement:
    start: int
    end: int
    data: dict[str, object]


@dataclass
class _TomlSection:
    header: tuple[str, ...] | None
    start: int
    end: int
    is_array: bool = False
    statements: list[_TomlStatement] = field(default_factory=list)

    def body_end(self) -> int:
        if self.statements:
            return self.statements[-1].end
        return self.start + 1 if self.header is not None else self.start


def codex_path(home: Path) -> Path:
    return expand_user_path(home) / ".codex" / "config.toml"


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("tool_output_token_limit must be a positive integer")


def codex_tool_output_token_limit(home: Path) -> int | None:
    path = codex_path(home)
    if not path.exists():
        return None
    try:
        raw = path.read_bytes().decode("utf-8")
        value = tomllib.loads(raw).get(_TOOL_OUTPUT_TOKEN_LIMIT)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _split_toml_lines(text: str) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        ch = text[index]
        if ch == "\n":
            lines.append(text[start:index])
            index += 1
            start = index
        elif ch == "\r" and index + 1 < length and text[index + 1] == "\n":
            lines.append(text[start:index])
            index += 2
            start = index
        else:
            index += 1
    if start < length:
        lines.append(text[start:])
    return lines


def _count_run(line: str, index: int, ch: str) -> int:
    end = index
    length = len(line)
    while end < length and line[end] == ch:
        end += 1
    return end - index


def _scan_single_line_string(line: str, index: int, quote: str) -> int:
    length = len(line)
    index += 1
    while index < length:
        ch = line[index]
        if quote == '"' and ch == "\\":
            index += 2 if index + 1 < length else 1
            continue
        if ch == quote:
            return index + 1
        index += 1
    return length


def _scan_line(line: str, state: _ScanState) -> _ScanState:
    in_multiline = state.in_multiline
    array_depth = state.array_depth
    inline_table_depth = state.inline_table_depth
    index = 0
    length = len(line)

    while index < length:
        if in_multiline == '"""':
            if line[index] == "\\":
                index += 2 if index + 1 < length else 1
                continue
            if line.startswith('"""', index):
                index += min(_count_run(line, index, '"'), 5)
                in_multiline = None
                continue
            index += 1
            continue

        if in_multiline == "'''":
            if line.startswith("'''", index):
                index += min(_count_run(line, index, "'"), 5)
                in_multiline = None
                continue
            index += 1
            continue

        ch = line[index]
        if ch == "#":
            break
        if line.startswith('"""', index):
            in_multiline = '"""'
            index += 3
            continue
        if line.startswith("'''", index):
            in_multiline = "'''"
            index += 3
            continue
        if ch in ('"', "'"):
            index = _scan_single_line_string(line, index, ch)
            continue
        if ch == "[":
            array_depth += 1
        elif ch == "]":
            array_depth = max(0, array_depth - 1)
        elif ch == "{":
            inline_table_depth += 1
        elif ch == "}":
            inline_table_depth = max(0, inline_table_depth - 1)
        index += 1

    return _ScanState(
        in_multiline=in_multiline,
        array_depth=array_depth,
        inline_table_depth=inline_table_depth,
    )


def _extract_trailing_comment(line: str) -> str:
    index = 0
    length = len(line)
    while index < length:
        ch = line[index]
        if ch == "#":
            ws_start = index
            while ws_start > 0 and line[ws_start - 1] in (" ", "\t"):
                ws_start -= 1
            return line[ws_start:]
        if line.startswith('"""', index):
            index += 3
            while index < length:
                if line[index] == "\\":
                    index += 2 if index + 1 < length else 1
                    continue
                if line.startswith('"""', index):
                    index += min(_count_run(line, index, '"'), 5)
                    break
                index += 1
            continue
        if line.startswith("'''", index):
            index += 3
            while index < length:
                if line.startswith("'''", index):
                    index += min(_count_run(line, index, "'"), 5)
                    break
                index += 1
            continue
        if ch in ('"', "'"):
            index = _scan_single_line_string(line, index, ch)
            continue
        index += 1
    return ""


def _extract_single_path(node: object) -> tuple[tuple[str, ...], bool] | None:
    path: list[str] = []
    is_array = False
    current = node
    while True:
        if isinstance(current, dict):
            if len(current) != 1:
                return None
            key, value = next(iter(current.items()))
            path.append(key)
            current = value
        elif isinstance(current, list):
            if len(current) != 1 or not isinstance(current[0], dict):
                return None
            is_array = True
            current = current[0]
        else:
            return None
        if current == {}:
            return tuple(path), is_array


def _parse_table_header(line: str) -> tuple[tuple[str, ...], bool]:
    parsed = tomllib.loads(line + "\n")
    extracted = _extract_single_path(parsed)
    if extracted is None:
        raise ValueError(f"unsupported TOML table header: {line.strip()!r}")
    return extracted


def _parse_statement(stmt_lines: list[str]) -> dict[str, object]:
    return tomllib.loads("\n".join(stmt_lines) + "\n")


def _parse_sections(lines: list[str]) -> list[_TomlSection]:
    sections = [_TomlSection(header=None, start=0, end=0)]
    state = _ScanState()
    stmt_start: int | None = None

    for index, line in enumerate(lines):
        if stmt_start is None and state.at_statement_start():
            stripped = line.lstrip(" \t")
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("["):
                sections[-1].end = index
                header, is_array = _parse_table_header(line)
                sections.append(
                    _TomlSection(
                        header=header,
                        start=index,
                        end=index + 1,
                        is_array=is_array,
                    )
                )
                state = _scan_line(line, state)
                continue
            stmt_start = index
            state = _scan_line(line, state)
            if state.at_statement_start():
                sections[-1].statements.append(
                    _TomlStatement(
                        start=stmt_start,
                        end=index + 1,
                        data=_parse_statement(lines[stmt_start : index + 1]),
                    )
                )
                stmt_start = None
        else:
            state = _scan_line(line, state)
            if state.at_statement_start() and stmt_start is not None:
                sections[-1].statements.append(
                    _TomlStatement(
                        start=stmt_start,
                        end=index + 1,
                        data=_parse_statement(lines[stmt_start : index + 1]),
                    )
                )
                stmt_start = None

    sections[-1].end = len(lines)
    return sections


def _skip_toml_string_or_comment(text: str, index: int) -> int | None:
    length = len(text)
    ch = text[index]
    if ch == "#":
        newline = text.find("\n", index)
        return length if newline == -1 else newline + 1
    if text.startswith('"""', index):
        cursor = index + 3
        while cursor < length:
            if text[cursor] == "\\":
                cursor += 2 if cursor + 1 < length else 1
                continue
            if text.startswith('"""', cursor):
                return cursor + min(_count_run(text, cursor, '"'), 5)
            cursor += 1
        return length
    if text.startswith("'''", index):
        cursor = index + 3
        while cursor < length:
            if text.startswith("'''", cursor):
                return cursor + min(_count_run(text, cursor, "'"), 5)
            cursor += 1
        return length
    if ch in ('"', "'"):
        return _scan_single_line_string(text, index, ch)
    return None


def _find_key_value_separator(text: str) -> int | None:
    index = 0
    length = len(text)
    while index < length:
        skipped = _skip_toml_string_or_comment(text, index)
        if skipped is not None:
            index = skipped
            continue
        if text[index] == "=":
            return index
        index += 1
    return None


def _statement_key_path(stmt_text: str) -> tuple[str, ...] | None:
    eq_pos = _find_key_value_separator(stmt_text)
    if eq_pos is None:
        return None
    key_text = stmt_text[:eq_pos].strip()
    if not key_text:
        return None
    try:
        parsed = tomllib.loads(f"{key_text} = 0\n")
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    current: object = parsed
    while isinstance(current, dict) and len(current) == 1:
        key, value = next(iter(current.items()))
        path.append(key)
        if value == 0:
            return tuple(path)
        current = value
    return None


def _find_inline_table_span(text: str) -> tuple[int, int] | None:
    length = len(text)
    eq_pos = _find_key_value_separator(text)
    if eq_pos is None:
        return None
    open_brace = eq_pos + 1
    while open_brace < length and text[open_brace] in (" ", "\t"):
        open_brace += 1
    if open_brace >= length or text[open_brace] != "{":
        return None

    depth = 0
    cursor = open_brace
    while cursor < length:
        skipped = _skip_toml_string_or_comment(text, cursor)
        if skipped is not None:
            cursor = skipped
            continue
        ch = text[cursor]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return open_brace, cursor
        cursor += 1
    return None


def _split_inline_table_entries(body: str) -> list[str]:
    entries: list[str] = []
    start = 0
    cursor = 0
    length = len(body)
    brace_depth = 0
    bracket_depth = 0

    while cursor < length:
        skipped = _skip_toml_string_or_comment(body, cursor)
        if skipped is not None:
            cursor = skipped
            continue
        ch = body[cursor]
        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
        elif ch == "," and brace_depth == 0 and bracket_depth == 0:
            part = body[start:cursor].strip()
            if part:
                entries.append(part)
            start = cursor + 1
        cursor += 1

    tail = body[start:].strip()
    if tail:
        entries.append(tail)
    return entries


def _inline_imladris_entry(config_value: str) -> str:
    return (
        f"imladris = {{ command = {_toml_basic_string(MCP_COMMAND)}, "
        f"env = {{ IMLADRIS_CONFIG = {_toml_basic_string(config_value)} }} }}"
    )


def _splice_inline_mcp_servers(
    lines: list[str],
    sections: list[_TomlSection],
    config_value: str,
) -> list[str] | None:
    root = sections[0]
    for statement in root.statements:
        stmt_text = "\n".join(lines[statement.start : statement.end])
        if _statement_key_path(stmt_text) != ("mcp_servers",):
            continue
        span = _find_inline_table_span(stmt_text)
        if span is None:
            continue
        open_brace, close_brace = span
        raw_entries = _split_inline_table_entries(stmt_text[open_brace + 1 : close_brace])
        kept_entries: list[str] = []
        for entry in raw_entries:
            parsed_entry = tomllib.loads(entry + "\n")
            if "imladris" not in parsed_entry:
                kept_entries.append(entry)
        kept_entries.append(_inline_imladris_entry(config_value))
        rebuilt = (
            f"{stmt_text[:open_brace]}{{ {', '.join(kept_entries)} }}{stmt_text[close_brace + 1 :]}"
        )
        result = list(lines)
        result[statement.start : statement.end] = _split_toml_lines(rebuilt)
        return result
    return None


def _is_imladris_only_statement(
    section: _TomlSection,
    statement: _TomlStatement,
) -> bool:
    if section.is_array:
        return False
    if section.header is None:
        if list(statement.data.keys()) != ["mcp_servers"]:
            return False
        servers = statement.data["mcp_servers"]
        return isinstance(servers, dict) and list(servers.keys()) == ["imladris"]
    if section.header == ("mcp_servers",):
        return list(statement.data.keys()) == ["imladris"]
    return False


def _strip_colliding_statements(lines: list[str]) -> list[str]:
    sections = _parse_sections(lines)
    remove_ranges: list[tuple[int, int]] = []
    for section in sections:
        for statement in section.statements:
            if _is_imladris_only_statement(section, statement):
                remove_ranges.append((statement.start, statement.end))
    if not remove_ranges:
        return list(lines)

    result = list(lines)
    for start, end in reversed(remove_ranges):
        del result[start:end]
    return result


def _extend_without_double_blank(out: list[str], tail: list[str]) -> None:
    start = 0
    if out and not out[-1].strip():
        while start < len(tail) and not tail[start].strip():
            start += 1
    out.extend(tail[start:])


def _splice_imladris_server(
    lines: list[str],
    block: list[str],
    config_value: str,
) -> list[str]:
    initial_sections = _parse_sections(lines)
    inline_spliced = _splice_inline_mcp_servers(lines, initial_sections, config_value)
    if inline_spliced is not None:
        return inline_spliced

    cleaned = _strip_colliding_statements(lines)
    sections = _parse_sections(cleaned)
    matching_indices = [
        index
        for index, section in enumerate(sections)
        if section.header is not None
        and section.header[:2] == _IMLADRIS_PATH
        and (len(section.header) > 2 or not section.is_array)
    ]
    if not matching_indices:
        result = list(cleaned)
        if result and result[-1].strip():
            result.append("")
        result.extend(block)
        return result

    matching_set = set(matching_indices)
    primary_index = matching_indices[0]
    out: list[str] = list(cleaned[sections[0].start : sections[0].end])

    for index in range(1, len(sections)):
        section = sections[index]
        if index not in matching_set:
            out.extend(cleaned[section.start : section.end])
            continue

        body_end = section.body_end()
        tail = cleaned[body_end : section.end]
        next_index = index + 1 if index + 1 < len(sections) else None
        next_is_matching = next_index in matching_set

        if index == primary_index:
            out.extend(block)
            if next_is_matching:
                non_blank = [line for line in tail if line.strip()]
                out.extend(non_blank)
            else:
                out.extend(tail)
            continue

        if next_is_matching:
            non_blank = [line for line in tail if line.strip()]
            out.extend(non_blank)
        elif next_index is None:
            non_blank = [line for line in tail if line.strip()]
            if non_blank:
                out.extend(non_blank)
            else:
                while out and not out[-1].strip():
                    out.pop()
        else:
            _extend_without_double_blank(out, tail)

    return out


def _splice_tool_output_token_limit(lines: list[str], limit: int) -> list[str]:
    rendered = f"{_TOOL_OUTPUT_TOKEN_LIMIT} = {limit}"
    sections = _parse_sections(lines)
    root = sections[0]
    result = list(lines)

    for statement in root.statements:
        if _TOOL_OUTPUT_TOKEN_LIMIT in statement.data:
            trailing_comment = _extract_trailing_comment(result[statement.end - 1])
            result[statement.start : statement.end] = [f"{rendered}{trailing_comment}"]
            return result

    if root.statements:
        insert_at = root.statements[-1].end
        result.insert(insert_at, rendered)
        return result

    first_table = root.end
    if first_table >= len(result):
        result.append(rendered)
        return result

    insert_at = first_table
    while insert_at > 0 and result[insert_at - 1].lstrip(" \t").startswith("#"):
        insert_at -= 1
    result[insert_at:insert_at] = [rendered, ""]
    return result


def _read_existing_toml_lines(path: Path) -> tuple[list[str], dict[str, object]]:
    if not path.exists():
        return [], {}
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"existing Codex config is not valid UTF-8 TOML: {exc}") from exc
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"existing Codex config is not valid TOML: {exc}") from exc
    return _split_toml_lines(text), parsed


def _write_validated_toml(
    path: Path,
    lines: list[str],
    *,
    expected_config_value: str | None = None,
    expected_limit: int | None = None,
) -> Path:
    output = "\n".join(lines) + "\n"
    try:
        parsed = tomllib.loads(output)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"failed to produce valid Codex TOML: {exc}") from exc
    if expected_config_value is not None:
        servers = parsed.get("mcp_servers")
        expected_entry = {
            "command": MCP_COMMAND,
            "env": {"IMLADRIS_CONFIG": expected_config_value},
        }
        if not isinstance(servers, dict) or servers.get("imladris") != expected_entry:
            raise ValueError("failed to produce valid mcp_servers.imladris table in Codex TOML")
    if expected_limit is not None:
        actual_limit = parsed.get(_TOOL_OUTPUT_TOKEN_LIMIT)
        if isinstance(actual_limit, bool) or actual_limit != expected_limit:
            raise ValueError("failed to set top-level tool_output_token_limit in Codex TOML")
    if path.exists():
        backup(path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(output.encode("utf-8"))
    return path


def set_codex_tool_output_token_limit(home: Path, limit: int) -> Path:
    _validate_limit(limit)
    path = codex_path(home)
    lines, _ = _read_existing_toml_lines(path)
    updated = _splice_tool_output_token_limit(lines, limit)
    return _write_validated_toml(path, updated, expected_limit=limit)


def _toml_basic_string(value: str) -> str:
    out = ['"']
    for ch in value:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:
            raise ValueError("TOML string cannot contain surrogate code points")
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif code < 0x20 or code in (0x7F, 0x85, 0x2028, 0x2029):
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _block(config_value: str) -> list[str]:
    block = [
        _HEADER,
        f"command = {_toml_basic_string(MCP_COMMAND)}",
        f"env = {{ IMLADRIS_CONFIG = {_toml_basic_string(config_value)} }}",
    ]
    tomllib.loads("\n".join(block) + "\n")
    return block


def wire_codex(
    home: Path,
    *,
    config_path: str | Path | None = None,
    tool_output_token_limit: int | None = None,
) -> Path:
    if tool_output_token_limit is not None:
        _validate_limit(tool_output_token_limit)
    path = codex_path(home)
    config_value = resolve_harness_config_value(home, config_path, scope="global")
    block = _block(config_value)
    lines, existing_doc = _read_existing_toml_lines(path)
    existing_servers = existing_doc.get("mcp_servers")
    if existing_servers is not None and not isinstance(existing_servers, dict):
        raise ValueError("existing Codex config defines mcp_servers as a non-table value")
    updated = _splice_imladris_server(lines, block, config_value)
    if tool_output_token_limit is not None:
        updated = _splice_tool_output_token_limit(updated, tool_output_token_limit)
    return _write_validated_toml(
        path,
        updated,
        expected_config_value=config_value,
        expected_limit=tool_output_token_limit,
    )
