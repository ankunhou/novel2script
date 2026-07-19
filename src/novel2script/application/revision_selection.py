"""为自动修订选择仍可执行的问题。"""

from collections import defaultdict
from collections.abc import Iterable

from novel2script.domain.screenplay import ReviewIssue
from novel2script.errors import Novel2ScriptError


def select_revision_issues(
    issues: Iterable[ReviewIssue],
    *,
    include_info: bool = False,
    only_errors: bool = False,
) -> dict[str, list[ReviewIssue]]:
    """按场景聚合修订目标，并统一约束严重级别筛选语义。"""

    if include_info and only_errors:
        raise Novel2ScriptError("修订筛选条件冲突：only_errors 与 include_info 不能同时启用。")

    selected: dict[str, list[ReviewIssue]] = defaultdict(list)
    for issue in issues:
        if issue.status not in {"open", "regressed"}:
            continue
        if only_errors and issue.severity != "error":
            continue
        if not only_errors and not include_info and issue.severity == "info":
            continue
        selected[issue.scene_id].append(issue)
    return dict(selected)
