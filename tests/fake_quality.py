"""人物语言档案假模型数据。"""

from typing import Any


def voice_bible_data() -> dict[str, Any]:
    return {
        "profiles": [
            {
                "character": "林舟",
                "rhythm": "短句，决定前会停顿。",
                "vocabulary": ["证据", "回去"],
                "avoids": ["空泛口号"],
                "subtext_strategy": "用追问隐藏不安。",
                "emotional_leak": "提到父亲时句尾变短。",
            }
        ]
    }
