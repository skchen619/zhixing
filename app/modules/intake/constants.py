"""intake 模块共享常量（不要在各模块重复定义）。"""
from __future__ import annotations

from app.core.errors import ErrorCode

# 门禁1允许人工修的基础信息字段（白名单，防止顺手改掉 org/customer 之类）
ALLOWED_BASIC_PATCH = frozenset({"name", "gender", "birth_date", "report_date", "phone_masked"})
GENDER_VALUES = frozenset({"male", "female", "unknown"})
# 这些失败与「环境/网络/输入」有关，重传同一文件允许就地重跑失败的解析阶段
RETRYABLE_ERROR_CODES = frozenset({
    ErrorCode.OCR_UNAVAILABLE,
    ErrorCode.OCR_FAILED,
    ErrorCode.OCR_EMPTY,
    ErrorCode.PARSE_FAILED,
    ErrorCode.EXTRACTION_FAILED,
})
JOB_DONE_STATUSES = frozenset({"succeeded", "skipped"})
