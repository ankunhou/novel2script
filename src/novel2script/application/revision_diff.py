"""生成场景版本之间便于审计的统一差异。"""

from difflib import unified_diff

from novel2script.domain.screenplay import SceneDraft


def scene_diff(before: SceneDraft, after: SceneDraft, left: int, right: int) -> str:
    """按 Pydantic JSON 表示比较两个场景版本。"""

    before_lines = before.model_dump_json(indent=2, exclude_none=True).splitlines()
    after_lines = after.model_dump_json(indent=2, exclude_none=True).splitlines()
    return "\n".join(
        unified_diff(
            before_lines,
            after_lines,
            fromfile=f"version-{left}",
            tofile=f"version-{right}",
            lineterm="",
        )
    )
