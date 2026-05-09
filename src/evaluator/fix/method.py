"""fix/method.py — 已废弃，保留空存根避免旧导入报错"""


class FixMethod:
    pass


class DataFixMethod(FixMethod):
    SUPPORTED_TYPES: set = set()

    def __init__(self, ci_data=None):
        pass

    def can_fix(self, issue_type: str) -> bool:
        return False

    def generate_content(self, issue, context) -> str:
        return ""


class LLMFixMethod(FixMethod):
    SUPPORTED_TYPES: set = set()

    def __init__(self, llm_client=None):
        pass

    def can_fix(self, issue_type: str) -> bool:
        return False

    def generate_content(self, issue, context) -> str:
        return ""
