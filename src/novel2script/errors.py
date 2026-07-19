"""应用可预期异常。"""


class Novel2ScriptError(Exception):
    """所有可向用户直接展示的异常基类。"""


class ProjectNotInitializedError(Novel2ScriptError):
    """当前目录不是已初始化的项目。"""


class ArtifactNotFoundError(Novel2ScriptError):
    """所需的上游产物不存在。"""


class ModelConfigurationError(Novel2ScriptError):
    """模型或密钥配置不完整。"""


class ModelOutputError(Novel2ScriptError):
    """模型输出在重试后仍无法通过结构校验。"""


class ModelRequestError(Novel2ScriptError):
    """鉴权、参数或资源不存在等不可重试的模型请求错误。"""
