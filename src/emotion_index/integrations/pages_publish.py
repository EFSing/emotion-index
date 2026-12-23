"""Validate the public bundle and publish it as a single Git root commit."""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import category

from emotion_index.domain.site_privacy import PRIVATE_SITE_TEXT


class PagesPublishError(ValueError):
    """A validation or publishing failure whose diagnostic omits sensitive input."""


@dataclass(frozen=True)
class SitePublication:
    commit: str
    branch: str
    files: tuple[str, ...]
    pushed: bool


_SITE_DATA_ID = "emotion-site-data"
_FILES = ("index.html", ".nojekyll", "dashboard-summary.json")
_SENSITIVE_ENV_NAME = re.compile(
    r"(?:^|_)(?:password|passwd|secret|token|cookie|api_key|device_key|bark_key|private_key|access_key)$",
    re.IGNORECASE,
)
_PRIVATE_KEYS = frozenset({
    "api_key", "author", "author_id", "author_handle", "author_name", "authorization", "bark_key",
    "body", "content", "cookie", "cookies", "device_key", "email", "file_path", "local_path",
    "password", "post_id", "post_text", "raw_text", "secret", "text", "token",
})
_IGNORED_HTML = frozenset({"iframe", "noembed", "noframes", "noscript", "plaintext", "style", "template",
                           "textarea", "title", "xmp"})


class _BundleHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.robots = []
        self.data_ids = 0
        self.data_blocks = []
        self._ignored = []
        self._reading = None

    def handle_starttag(self, tag, attrs):
        if self._ignored:
            if tag == "template" and self._ignored[-1] == "template":
                self._ignored.append(tag)
            return
        if tag in _IGNORED_HTML:
            self._ignored.append(tag)
            return
        attributes = dict(attrs)
        if any(key == "id" and value == _SITE_DATA_ID for key, value in attrs):
            self.data_ids += 1
            if (tag == "script" and len(attributes) == len(attrs)
                    and attributes.get("type") == "application/json"):
                self._reading = []
        if tag == "meta" and any(key == "name" and (value or "").casefold() == "robots" for key, value in attrs):
            self.robots.append(attributes.get("content") if len(attributes) == len(attrs) else None)

    def handle_endtag(self, tag):
        if self._ignored:
            if self._ignored[-1] == tag and tag != "plaintext":
                self._ignored.pop()
            return
        if tag == "script" and self._reading is not None:
            self.data_blocks.append("".join(self._reading))
            self._reading = None

    def handle_data(self, data):
        if self._reading is not None:
            self._reading.append(data)


def _invalid_constant(value: str) -> None:
    raise ValueError("non-finite JSON number")


def _unique_object(pairs: list[tuple]) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON field")
    return value


def _require_schema(payload: object) -> None:
    if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise ValueError("unsupported site schema")


def _scan_text(raw: str, secrets: tuple[str, ...]) -> None:
    decoded = unescape(raw)
    for text in (raw, decoded):
        if PRIVATE_SITE_TEXT.search(text) or any(secret in text for secret in secrets):
            raise PagesPublishError("站点产物包含敏感内容。")


def _scan_payload(payload: dict, secrets: tuple[str, ...]) -> None:
    pending = [payload]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if any(key.casefold() in _PRIVATE_KEYS for key in item):
                raise PagesPublishError("站点产物包含非公开字段。")
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            _scan_text(item, secrets)


def validate_site_bundle(
    html_text: str, summary_payload: dict, *, forbidden_secrets: tuple[str, ...] = (),
) -> tuple[bytes, bytes]:
    """Return the exact UTF-8 bytes approved for local and Git publication."""
    if not isinstance(html_text, str) or not html_text.strip():
        raise PagesPublishError("站点 HTML 不能为空。")
    parser = _BundleHTML()
    try:
        parser.feed(html_text)
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        raise PagesPublishError("站点 HTML 格式无效。") from None
    if parser.robots != ["noindex,nofollow"]:
        raise PagesPublishError("站点 HTML 必须包含 noindex,nofollow robots 标记。")
    if parser.data_ids != 1 or len(parser.data_blocks) != 1:
        raise PagesPublishError("站点 HTML 必须包含一个封闭的 emotion-site-data JSON 脚本。")
    try:
        embedded = json.loads(
            parser.data_blocks[0], parse_constant=_invalid_constant, object_pairs_hook=_unique_object,
        )
        _require_schema(embedded)
        json.dumps(embedded, allow_nan=False)
        _require_schema(summary_payload)
        summary_text = json.dumps(summary_payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        summary = json.loads(summary_text, object_pairs_hook=_unique_object)
        html_bytes, summary_bytes = html_text.encode("utf-8"), summary_text.encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise PagesPublishError("站点 HTML 与公开摘要必须包含有效的 schema_version=1 JSON 对象。") from None
    env_secrets = (value for key, value in os.environ.items() if _SENSITIVE_ENV_NAME.search(key))
    secrets = tuple({value.strip() for value in (*forbidden_secrets, *env_secrets) if len(value.strip()) >= 8})
    for raw in (html_text, summary_text):
        _scan_text(raw, secrets)
    for payload in (embedded, summary):
        _scan_payload(payload, secrets)
    return html_bytes, summary_bytes


def _remote_destination(remote_url: str | None) -> str:
    if not remote_url:
        raise PagesPublishError("请设置 EMOTION_INDEX_PAGES_REMOTE_URL 或传入 --remote-url。")
    if (remote_url.startswith("-") or remote_url != remote_url.strip()
            or any(category(char).startswith("C") for char in remote_url)):
        raise PagesPublishError("Pages 远端地址无效。")
    path = Path(remote_url)
    if path.is_absolute() or re.match(r"^[^/\\:]+:", remote_url):
        return remote_url
    try:
        return os.path.abspath(remote_url)
    except (OSError, ValueError):
        raise PagesPublishError("Pages 远端地址无效。") from None


def _git(work: Path, environment: dict[str, str], operation: str, *args: str, timeout: int = 40) -> str:
    try:
        process = subprocess.run(
            ["git", "-c", "core.hooksPath=disabled-hooks", "-c", "pack.threads=1",
             "-c", "pack.windowMemory=16m", "-c", "gc.auto=0", *args],
            cwd=work, env=environment, capture_output=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise PagesPublishError(f"{operation}超时。") from None
    except (OSError, ValueError):
        raise PagesPublishError(f"无法运行 Git 执行{operation}。") from None
    if process.returncode:
        raise PagesPublishError(f"{operation}失败（Git 退出码 {process.returncode}）。")
    return process.stdout.strip()


def pages_settings() -> tuple[str | None, str | None]:
    return os.environ.get("EMOTION_INDEX_PAGES_REMOTE_URL"), os.environ.get("EMOTION_INDEX_PAGES_BRANCH")


def publish_pages(
    html_text: str, summary_payload: dict, *, remote_url: str | None = None, branch: str = "gh-pages",
    ssh_command: str | None = None, message: str = "Publish emotion index dashboard", dry_run: bool = False,
    favicon_svg: str | None = None,
) -> SitePublication:
    """Build a clean parentless commit in a temporary repository and optionally push it."""
    if (not branch or branch.startswith(("-", "refs/")) or branch.casefold() in {"main", "master", "head"}
            or any(category(char).startswith("C") for char in branch)):
        raise PagesPublishError("Pages 发布分支无效或为主分支。")
    if not message.strip():
        raise PagesPublishError("Pages 提交消息不能为空。")
    ref = f"refs/heads/{branch}"
    destination = None if dry_run else _remote_destination(remote_url)
    html_bytes, summary_bytes = validate_site_bundle(html_text, summary_payload)
    entries = list(zip(_FILES, (html_bytes, b"", summary_bytes), strict=True))
    if favicon_svg is not None:
        if not isinstance(favicon_svg, str) or not favicon_svg.strip():
            raise PagesPublishError("站点 favicon.svg 不能为空。")
        env_secrets = (value for key, value in os.environ.items() if _SENSITIVE_ENV_NAME.search(key))
        secrets = tuple({value.strip() for value in env_secrets if len(value.strip()) >= 8})
        _scan_text(favicon_svg, secrets)
        entries.append(("favicon.svg", favicon_svg.encode("utf-8")))
    published_files = tuple(name for name, _ in entries)
    with TemporaryDirectory(prefix="emotion-index-pages-") as directory:
        work = Path(directory)
        configured_ssh = os.environ.get("EMOTION_INDEX_PAGES_SSH_COMMAND") or os.environ.get("GIT_SSH_COMMAND")
        command = ssh_command if ssh_command is not None else configured_ssh
        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        environment.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(work / "empty-gitconfig"),
            GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file:git:http:https:ssh",
        )
        _git(work, environment, "校验 Pages 发布分支", "check-ref-format", ref)
        _git(work, environment, "初始化隔离仓库", "init", "--quiet", "--template=")
        for filename, content in entries:
            (work / filename).write_bytes(content)
            blob = _git(work, environment, "写入静态文件", "hash-object", "-w", "--no-filters", "--", filename)
            _git(work, environment, "暂存静态文件", "update-index", "--add", "--cacheinfo", "100644", blob, filename)
        tree = _git(work, environment, "构建站点文件树", "write-tree")
        commit = _git(
            work, environment, "创建孤立提交", "-c", "user.name=Emotion Index Pages",
            "-c", "user.email=emotion-index-pages@localhost", "-c", "commit.gpgSign=false",
            "commit-tree", tree, "-m", message,
        )
        _git(work, environment, "设置隔离仓库 HEAD", "update-ref", "HEAD", commit)
        ancestry = _git(work, environment, "检查根提交", "rev-list", "--parents", "-1", "HEAD")
        if not commit or ancestry.split() != [commit]:
            raise PagesPublishError("Pages 发布必须恰好包含一个根提交。")
        if destination is not None:
            if command:
                environment["GIT_SSH_COMMAND"] = command
            _git(
                work, environment, "推送 Pages 静态分支",
                "push", "--force", "--", destination, f"HEAD:{ref}", timeout=120,
            )
        return SitePublication(commit, branch, published_files, destination is not None)
