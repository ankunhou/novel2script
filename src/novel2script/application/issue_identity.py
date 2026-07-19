"""审查问题的稳定作用域和精确内容签名。"""

import hashlib
import json
import re
import unicodedata

from novel2script.domain.screenplay import ReviewIssue

ISSUE_IDENTITY_VERSION = "issue-identity-v1"


def issue_scope_key(issue: ReviewIssue) -> str:
    """返回检查来源与规则组成的稳定作用域键。"""

    origin = _normalize_token(issue.origin) or "review"
    check = _normalize_token(issue.check_code) or _normalize_token(issue.category)
    return f"{origin}:{check}"


def issue_signature(issue: ReviewIssue) -> str:
    """计算问题事实的精确签名；修复建议不参与身份。"""

    payload = {
        "version": ISSUE_IDENTITY_VERSION,
        "scope": issue_scope_key(issue),
        "scene_id": _normalize_token(issue.scene_id),
        "category": _normalize_token(issue.category),
        "description": normalize_identity_text(issue.description),
        "evidence": sorted(
            {normalized for item in issue.evidence if (normalized := normalize_identity_text(item))}
        ),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def issue_key(film_number: int, epoch: int, signature: str) -> str:
    """为某一电影纪元内的精确问题生成短键。"""

    payload = f"{film_number}|{epoch}|{signature}".encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def normalize_identity_text(value: str) -> str:
    """统一 Unicode、大小写和空白，避免排版差异改变身份。"""

    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"\s+", " ", normalized)


def _normalize_token(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())
