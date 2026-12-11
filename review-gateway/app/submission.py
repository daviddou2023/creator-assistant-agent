import hashlib
import json
from typing import Any

# 自定义异常类
class IdempotencyConflictError(Exception):
    """同一个幂等键被用于不同请求内容。"""


# 计算请求指纹
def make_fingerprint(
    *, # 强制关键字参数
    operation: str, # 区分创建任务和提交纠偏子任务
    payload: dict[str, Any], # 请求体的字典格式
) -> str:
    # 把操作类型+请求体包成一个整体再哈希
    content = {
        "operation": operation,
        "payload": payload,
    }

    encoded = json.dumps(
        content,
        ensure_ascii=False, # 中文不转
        sort_keys=True, # 字典键按字母排序
        separators=(",", ":"), # 默认逗号和冒号带空格
    ).encode("utf-8")

    # 用哈希而不是存原文，哈希定长、省空间、不暴露请求内容
    return hashlib.sha256(encoded).hexdigest()