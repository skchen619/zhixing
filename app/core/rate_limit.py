"""单进程内滑动窗口限流。

为什么不是第三方库/Redis：
- 当前演示是单进程，单测/离线要零依赖；限流算法本身很小，引入 Redis 会把部署复杂度抬高一个量级。
- 多 worker/多实例时每个进程独立计数（总限额 = 单进程限额 × 进程数），分布式限流另立 feature。

为什么在端点函数里调用而不是 FastAPI Depends：
- 需要固定的顺序「认证 404 → 角色 403 → 限流 429 → 业务」；依赖图的子依赖求解顺序不保证，
  无权用户不应先被计一次数。
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

CATEGORY_LIMITS = {
    "original": "rate_limit_original_per_min",
    "checkin": "rate_limit_checkin_per_min",
    "review": "rate_limit_review_per_min",
    "login": "rate_limit_login_per_min",
}
SWEEP_EVERY = 256
logger = logging.getLogger("zhixing.rate_limit")


class SlidingWindowLimiter:
    """按 key 记录时间戳的滑动窗口；线程安全，时钟可注入。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 4096) -> None:
        self._clock = clock
        # key -> (时间戳队列, 该桶使用的窗口秒数)；窗口按桶保存，sweep 不会拿别的类别窗口误删
        self._buckets: dict[str, tuple[deque[float], int]] = {}
        # 最后活动时间（含被 429 的请求）：驱逐时不能用「被挡住的人最久没 append」来排序
        self._last_seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._checks = 0
        self._max_keys = max_keys

    def check(self, key: str, *, limit: int, window_seconds: int) -> int:
        """返回 0 表示放行；返回正数表示需要等待的秒数（至少 1）。"""
        if limit <= 0 or window_seconds <= 0:  # pragma: no cover - 配置层已 gt=0
            raise ValueError("limit/window_seconds 必须为正数")
        with self._lock:
            # 时间必须在锁内取：否则两个线程可能带着乱序的 now 进锁，deque 不再单调
            now = self._clock()
            self._last_seen[key] = now
            entry = self._buckets.get(key)
            if entry is None:
                bucket: deque[float] = deque()
                self._buckets[key] = (bucket, window_seconds)
            else:
                bucket, window_seconds = entry
            cutoff = now - window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                # 最早一条过期后才能再进；向上取整，避免返回 0 秒的“立刻重试”
                return max(1, math.ceil(bucket[0] + window_seconds - now))
            bucket.append(now)
            self._checks += 1
            if self._checks % SWEEP_EVERY == 0:
                self._sweep_locked(now)
            return 0

    def _sweep_locked(self, now: float) -> None:
        stale = [
            key
            for key, (bucket, window_seconds) in self._buckets.items()
            if not bucket or bucket[-1] <= now - window_seconds
        ]
        for key in stale:
            self._buckets.pop(key, None)
            self._last_seen.pop(key, None)
        # 兜底硬上限：优先淘汰「最久没有活动」的桶；last_seen 含 429 请求，
        # 所以正在被限流的用户不会被当成「最久没活动」优先解锁。
        if len(self._buckets) > self._max_keys:
            ordered = sorted(
                self._buckets,
                key=lambda key: self._last_seen.get(key, float("-inf")),
            )
            for key in ordered[: len(self._buckets) - self._max_keys]:
                self._buckets.pop(key, None)
                self._last_seen.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._last_seen.clear()
            self._checks = 0

    def size(self) -> int:  # pragma: no cover - 测试/排查用
        with self._lock:
            return len(self._buckets)


_limiter = SlidingWindowLimiter()


def reset_rate_limiter() -> None:
    """测试装置用：清空进程级计数。"""
    _limiter.reset()


def enforce_rate_limit(user, category: str) -> None:
    """超限抛 429 AppError；调用方必须在认证/角色依赖之后、业务函数之前调用。"""
    if not settings.rate_limit_enabled:
        return
    setting_name = CATEGORY_LIMITS.get(category)
    if setting_name is None:  # pragma: no cover - 代码写错时尽早炸
        raise ValueError(f"未知限流类别: {category}")
    retry_after = _limiter.check(
        f"{category}:{user.id}",
        limit=getattr(settings, setting_name),
        window_seconds=settings.rate_limit_window_seconds,
    )
    if retry_after:
        # 只记身份 id/类别/等待秒数：不把报告/客户 id 写进日志，避免日志变 PII 面
        logger.warning(
            "rate_limited user=%s category=%s retry_after=%s",
            user.id, category, retry_after,
        )
        raise AppError(
            ErrorCode.RATE_LIMITED,
            f"请求太频繁，请 {retry_after} 秒后再试",
            429,
            detail={"retry_after_s": retry_after},
            headers={"Retry-After": str(retry_after)},
        )
