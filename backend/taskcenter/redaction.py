"""敏感信息脱敏（P-26 / B1）：对事件、评论与证据按「密钥形态」做掩码，入库前生效。

任务中心的事件流水会被公网网关原样下发到浏览器，因此评论、流转说明、验收证据等自由文本
在写入前统一经过本模块：命中密钥形态的片段替换为 ``***``，并在事件 data 里记 ``redactions`` 计数。
本轮不保留原文（无受控存储），只做「公网可见即已脱敏」。

设计口径：
  * 只掩码「高置信度的密钥形态」——已知前缀的厂商 token、Bearer、key=value 赋值、私钥块、
    带口令的 URL、JWT；普通文本、代码片段、行号引用不受影响。
  * 赋值类规则保留键名（如 ``password=***``），便于排障时看出这里原本是一个口令字段。
  * 规则按顺序应用，先长后短；每条规则独立计数。
"""
from __future__ import annotations

import re
from typing import Any

MASK = "***"

# (pattern, replacement)：replacement 为函数或含分组的模板字符串
_RULES: list[tuple[re.Pattern[str], Any]] = [
    # PEM 私钥块（跨行）
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[PRIVATE KEY REDACTED]",
    ),
    # 带口令的数据库 / 协议 URL：postgresql://user:pass@host
    (
        re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]{1,64}):([^/\s@]{1,128})@"),
        lambda m: f"{m.group(1)}{MASK}:{MASK}@",
    ),
    # JWT（三段 base64url，首段 eyJ）
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        MASK,
    ),
    # 已知前缀的厂商 token
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}\b"), "sk-***"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "gh*_***"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "github_pat_***"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "xox*-***"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "AIza***"),
    # Authorization: Bearer <token> / 裸 Bearer
    (
        re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{12,}"),
        lambda m: f"{m.group(1)} {MASK}",
    ),
    # key=value / key: value 赋值形态（password / token / secret / api_key ...）
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|auth[_-]?token|refresh[_-]?token|client[_-]?secret|secret[_-]?key)"
            r"(\s*[:=]\s*)"
            r"([\"']?)([^\s\"'&,;]{4,})"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}",
    ),
]


def redact_text(text: str) -> tuple[str, int]:
    """返回 (脱敏后的文本, 命中次数)。非字符串原样返回。"""
    if not isinstance(text, str) or not text:
        return text, 0
    total = 0
    out = text
    for pattern, repl in _RULES:
        out, n = pattern.subn(repl, out)
        total += n
    return out, total


def redact_data(obj: Any) -> tuple[Any, int]:
    """递归脱敏 dict / list / str；其他类型原样返回。"""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, list):
        total = 0
        out_list = []
        for item in obj:
            masked, n = redact_data(item)
            out_list.append(masked)
            total += n
        return out_list, total
    if isinstance(obj, dict):
        total = 0
        out_dict: dict[str, Any] = {}
        for key, value in obj.items():
            if isinstance(key, str):
                key2, nk = redact_text(key)
                total += nk
            else:
                key2 = key
            masked, n = redact_data(value)
            out_dict[key2] = masked
            total += n
        return out_dict, total
    return obj, 0
