"""Fail-closed privacy checks for staged files and outgoing commits.

Reports only risk categories, paths and line numbers; never prints matched values.
"""
import json
import re
import subprocess
import sys
from pathlib import PurePosixPath


BASELINE = "172ffa2262fde1742c68b4938a103ec029e144e2"  # v0.1.0
REPOSITORY = "restartnora18-eng/miaomiao-trading"
MAX_BYTES = 1_000_000
BLOCKED_DIRS = {".agents", ".codex", ".direnv", ".secrets", ".local_backups",
                ".freqtrade_jobs", ".freqtrade_backtests", ".hyperopt_jobs",
                "data", "user_data", "screenshots", "backup", "backups", "logs"}
BLOCKED_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".feather", ".parquet", ".fthypt",
                    ".jsonl", ".log", ".csv", ".tsv", ".zip", ".bak", ".backup",
                    ".pem", ".key", ".p12", ".pfx", ".sqlite-wal", ".sqlite-shm",
                    ".sqlite3-wal", ".sqlite3-shm", ".db-wal", ".db-shm")
TOKEN = re.compile(rb"(?:ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{20,})")
PRIVATE_KEY = re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")
LITERAL_CREDENTIAL = re.compile(rb'''(?i)(?:["'](?:api[_-]?key|api[_-]?secret|password|secret|token|authorization)["']|\b(?:API_KEY|API_SECRET|PASSWORD|SECRET|TOKEN)\b)\s*[:=]\s*["']([^"']{8,})["']''')
EMAIL = re.compile(rb"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
HOME_PATH = re.compile(rb"/(?:Users|home)/[^/\s\"'`<>]+/|[A-Z]:\\\\Users\\\\", re.I)
PRIVATE_IP = re.compile(rb"\b(?:10\.(?:\d{1,3}\.){2}|192\.168\.(?:\d{1,3}\.)|172\.(?:1[6-9]|2\d|3[01])\.(?:\d{1,3})\.)\d{1,3}\b")


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True)
    if result.returncode:
        raise RuntimeError("Git 检查失败；已停止提交或推送")
    return result.stdout


def anonymous(address):
    value = address.strip().lower()
    return value.endswith(b"@users.noreply.github.com") or value == b"noreply@github.com"


def identity_issues():
    issues = []
    if git("config", "--bool", "--get", "user.useConfigOnly").strip() != b"true":
        issues.append("身份配置：必须启用 user.useConfigOnly")
    for role in ("AUTHOR", "COMMITTER"):
        result = subprocess.run(["git", "var", f"GIT_{role}_IDENT"], capture_output=True)
        match = re.search(rb"<([^<>]+)>", result.stdout) if result.returncode == 0 else None
        if not match or not anonymous(match.group(1)):
            issues.append(f"{role.lower()}：必须使用 GitHub noreply 邮箱")
    return issues


def path_issue(path):
    p = PurePosixPath(path)
    lower = path.lower()
    name = p.name.lower()
    if p.is_absolute() or ".." in p.parts or any(part.lower() in BLOCKED_DIRS for part in p.parts):
        return "禁止目录或路径"
    if name == ".env" or name.startswith(".env.") or name.endswith(".local.json"):
        return "本地配置"
    if "secret" in name or "credential" in name or name.endswith(BLOCKED_SUFFIXES):
        return "敏感文件类型"
    if lower.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".pdf")):
        return "图片或文档需单独审查"
    return None


def scan_bytes(path, data):
    issues = []
    if len(data) > MAX_BYTES or b"\0" in data:
        return [f"{path}：文件过大或为二进制"]
    patterns = (("私钥块", PRIVATE_KEY), ("密钥格式", TOKEN),
                ("硬编码认证值", LITERAL_CREDENTIAL), ("本机路径", HOME_PATH),
                ("私网地址", PRIVATE_IP))
    for label, pattern in patterns:
        for match in pattern.finditer(data):
            line = data.count(b"\n", 0, match.start()) + 1
            issues.append(f"{path}:{line}：{label}")
    for match in EMAIL.finditer(data):
        if not anonymous(match.group()) and not match.group().lower().endswith(b"@example.com"):
            line = data.count(b"\n", 0, match.start()) + 1
            issues.append(f"{path}:{line}：非匿名邮箱")
    if path.lower().endswith(".json"):
        try:
            value = json.loads(data)
        except ValueError:
            value = None
        def visit(item):
            if isinstance(item, dict):
                for key, child in item.items():
                    if any(word in key.lower() for word in ("password", "secret", "token", "api_key", "apikey")) and child:
                        issues.append(f"{path}：非空认证字段")
                    visit(child)
            elif isinstance(item, list):
                for child in item:
                    visit(child)
        visit(value)
    return issues


def scan_file(path, revision):
    issue = path_issue(path)
    if issue:
        return [f"{path}：{issue}"]
    data = git("show", f"{revision}:{path}")
    return scan_bytes(path, data)


def staged():
    issues = identity_issues()
    paths = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    for raw in filter(None, paths.split(b"\0")):
        issues.extend(scan_file(raw.decode("utf-8", "replace"), ""))
    return issues


def push(remote_name, remote_url, lines):
    issues = identity_issues()
    if remote_name != "origin" or REPOSITORY.lower() not in remote_url.lower():
        issues.append("推送目标：不是指定的原 GitHub 仓库")
    seen = set()
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            issues.append("推送引用：格式无效")
            continue
        local_ref, local_oid, remote_ref, remote_oid = parts
        if local_oid == "0" * 40 or remote_ref == "refs/heads/main" or remote_ref.startswith("refs/tags/"):
            issues.append("推送引用：禁止删除、直推 main 或直接推标签")
            continue
        if not remote_ref.startswith("refs/heads/"):
            issues.append("推送引用：只允许开发分支")
            continue
        if subprocess.run(["git", "merge-base", "--is-ancestor", BASELINE, local_oid]).returncode:
            issues.append("版本关系：待推送分支未继承 v0.1.0 安全基线")
            continue
        if remote_oid != "0" * 40 and subprocess.run(["git", "merge-base", "--is-ancestor", remote_oid, local_oid]).returncode:
            issues.append("版本关系：远端分支不是待推送提交的祖先；禁止强制更新")
            continue
        for commit in git("rev-list", f"{BASELINE}..{local_oid}").decode().splitlines():
            if commit in seen:
                continue
            seen.add(commit)
            authors = git("show", "-s", "--format=%ae%x00%ce", commit).strip().split(b"\0")
            if len(authors) != 2 or not all(anonymous(x) for x in authors):
                issues.append(f"{commit[:12]}：作者或提交者邮箱非匿名")
            issues.extend(scan_bytes(f"{commit[:12]}:提交说明", git("show", "-s", "--format=%B", commit)))
            paths = git("diff-tree", "--no-commit-id", "--name-only", "--diff-filter=ACMR", "-r", "-z", commit)
            for raw in filter(None, paths.split(b"\0")):
                issues.extend(scan_file(raw.decode("utf-8", "replace"), commit))
    return issues


def main():
    try:
        if sys.argv[1:] == ["staged"]:
            issues = staged()
        elif len(sys.argv) == 4 and sys.argv[1] == "push":
            issues = push(sys.argv[2], sys.argv[3], sys.stdin.read().splitlines())
        else:
            issues = ["用法错误"]
    except (OSError, RuntimeError, UnicodeError):
        issues = ["安全检查执行失败，已阻止操作"]
    if issues:
        for issue in sorted(set(issues)):
            print("隐私检查阻止：" + issue, file=sys.stderr)
        return 1
    print("隐私检查通过", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
