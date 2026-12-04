"""发布前扫描：key、口令、私钥、内网地址、手机号、云开发环境 id、openid 一类的值。

    python scripts/scan_secrets.py .            # 有命中退出码 1
命中只打印「文件:行号:规则」和遮掉中间的片段，不打印完整值。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

RULES = [
    ("openai/dashscope 风格 key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("腾讯云 SecretId", re.compile(r"\bAKID[A-Za-z0-9]{13,}")),
    ("阿里云 AccessKey", re.compile(r"\bLTAI[A-Za-z0-9]{12,}")),
    ("AWS AccessKey", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("口令赋值", re.compile(r"(?i)\b(password|passwd|secret_?key|api_?key|access_?token)\b\s*[:=]\s*['\"]?[^\s'\"<>{}$]{6,}")),
    ("站点个人令牌", re.compile(r"\batlas_pat_[A-Za-z0-9_-]{20,}")),
    ("云开发环境 id", re.compile(r"\bcloud1-[a-z0-9]{6,}")),
    ("微信 openid", re.compile(r"\bo[A-Za-z0-9_-]{27}\b")),
    ("内网 IP", re.compile(r"\b(10\.\d{1,3}|172\.(1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b")),
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("PEM 文件", re.compile(r"[\w./\\-]+\.pem\b")),
]
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
SKIP_FILES: set[str] = set()
TEXT_EXT = {".md", ".py", ".json", ".txt", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".js", ".ts", ".sh", ".ps1", ""}
ALLOW = {
    "13800000000",  # 站点演示号，公开示例用
}


def mask(s: str) -> str:
    return s if len(s) <= 6 else f"{s[:3]}…{s[-2:]}"


def scan(root: Path):
    hits = []
    for p in sorted(root.rglob("*")):
        if p.is_dir() or any(part in SKIP_DIRS for part in p.parts) or p.name in SKIP_FILES:
            continue
        if p.suffix.lower() not in TEXT_EXT:
            continue
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(lines, 1):
            for name, rx in RULES:
                for m in rx.finditer(line):
                    if m.group(0) in ALLOW or p.name == "scan_secrets.py":
                        continue
                    hits.append((p.relative_to(root), n, name, mask(m.group(0))))
    return hits


def main(argv=None) -> int:
    root = Path((argv or sys.argv[1:] or ["."])[0]).resolve()
    hits = scan(root)
    for f, n, name, frag in hits:
        print(f"{f}:{n}: {name}: {frag}")
    print(f"扫描 {root}：{len(hits)} 处命中")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
