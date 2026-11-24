"""接口限流（T1）：滑动窗口核心、配置校验、错误码与 Retry-After。

T2 会在这里追加四个端点的 HTTP 行为；本文件先锁定纯逻辑，时间用假时钟，不 sleep。
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.errors import AppError, ErrorCode


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _limiter(clock: FakeClock):
    from app.core.rate_limit import SlidingWindowLimiter

    return SlidingWindowLimiter(clock=clock)


def test_limiter_allows_limit_then_returns_retry_after():
    clock = FakeClock()
    limiter = _limiter(clock)
    key = "original:usr_1"

    assert limiter.check(key, limit=2, window_seconds=60) == 0
    clock.advance(1)
    assert limiter.check(key, limit=2, window_seconds=60) == 0

    clock.advance(1)  # now=1002；最早一条在 1000，窗口到 1060
    retry = limiter.check(key, limit=2, window_seconds=60)
    assert retry == 58

    clock.advance(retry)  # now=1060，最早一条刚好过期
    assert limiter.check(key, limit=2, window_seconds=60) == 0


def test_limiter_isolated_by_key():
    clock = FakeClock()
    limiter = _limiter(clock)

    assert limiter.check("original:usr_a", limit=1, window_seconds=60) == 0
    assert limiter.check("original:usr_a", limit=1, window_seconds=60) > 0
    # 另一个用户 / 另一个类别不受影响
    assert limiter.check("original:usr_b", limit=1, window_seconds=60) == 0
    assert limiter.check("checkin:usr_a", limit=1, window_seconds=60) == 0


def test_limiter_reset_clears_all_buckets():
    clock = FakeClock()
    limiter = _limiter(clock)

    assert limiter.check("review:usr_a", limit=1, window_seconds=60) == 0
    assert limiter.check("review:usr_a", limit=1, window_seconds=60) > 0

    limiter.reset()

    assert limiter.check("review:usr_a", limit=1, window_seconds=60) == 0


class _ProbeLock:
    """记录 acquire 次数与最大并发持有者的锁包装；用来证明 check 真的走了临界区。"""

    def __init__(self) -> None:
        self._inner = threading.Lock()
        self.acquires = 0
        self.holders = 0
        self.max_holders = 0

    def __enter__(self):
        self._inner.acquire()
        self.acquires += 1
        self.holders += 1
        self.max_holders = max(self.max_holders, self.holders)
        return self

    def __exit__(self, exc_type, exc, tb):
        self.holders -= 1
        self._inner.release()
        return False


def test_limiter_concurrent_counts_do_not_lose_slots():
    limiter = _limiter(FakeClock())
    probe = _ProbeLock()
    limiter._lock = probe
    limit = 50
    threads = 8
    attempts = 50
    barrier = threading.Barrier(threads)
    results: list[int] = []
    results_lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        local = [limiter.check("concurrent:usr", limit=limit, window_seconds=60)
                 for _ in range(attempts)]
        with results_lock:
            results.extend(local)

    with ThreadPoolExecutor(max_workers=threads) as pool:
        list(pool.map(lambda _: worker(), range(threads)))

    assert sum(1 for value in results if value == 0) == limit, "并发下允许次数必须恰好等于 limit"
    assert all(value > 0 for value in results if value != 0), "超限返回值必须为正数秒"
    assert probe.acquires == threads * attempts, "check 必须每次都进入锁；否则锁被绕开"
    assert probe.max_holders == 1, "临界区不能同时被两个线程持有"


def test_sweep_respects_each_buckets_own_window():
    """不同窗口的桶不能按调用者的窗口被误删（当前只有一个全局窗口，但机制必须正确）。"""
    clock = FakeClock()
    limiter = _limiter(clock)

    for _ in range(5):
        assert limiter.check("long:usr", limit=5, window_seconds=3600) == 0
    assert limiter.check("expired:usr", limit=1, window_seconds=60) == 0
    assert limiter.size() == 2

    clock.advance(100)  # 超过 60s，但远未超过 3600s
    for _ in range(256):  # 触发 sweep
        limiter.check("short:usr", limit=1000, window_seconds=60)

    # expired 桶（60s）应被清掉；long 桶（3600s）必须保留
    assert limiter.size() == 2, "sweep 应该清掉真过期桶、保留长窗口桶"
    assert limiter.check("long:usr", limit=5, window_seconds=3600) > 0, "长窗口桶被短窗口 sweep 误删"


def test_config_rejects_non_positive_rate_limits():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rate_limit_original_per_min=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rate_limit_checkin_per_min=-1)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rate_limit_review_per_min=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rate_limit_window_seconds=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, rate_limit_window_seconds=-1)


def test_disabled_rate_limit_does_not_count(monkeypatch):
    from app.core.rate_limit import enforce_rate_limit, reset_rate_limiter

    class _User:
        id = "usr_disabled"

    reset_rate_limiter()
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "rate_limit_original_per_min", 1)

    for _ in range(5):
        enforce_rate_limit(_User(), "original")  # 不应抛 429

    # 重新打开后第一发必须放行，证明关闭期间没有计数
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    enforce_rate_limit(_User(), "original")
    with pytest.raises(AppError):
        enforce_rate_limit(_User(), "original")


def test_rate_limit_error_has_retry_after_header():
    error = AppError(
        ErrorCode.RATE_LIMITED,
        "请求太频繁，请 5 秒后再试",
        429,
        detail={"retry_after_s": 5},
        headers={"Retry-After": "5"},
    )

    assert error.status_code == 429
    assert error.headers == {"Retry-After": "5"}


def test_rate_limited_logs_warning_without_pii(caplog, monkeypatch):
    from app.core.rate_limit import enforce_rate_limit, reset_rate_limiter

    class _User:
        id = "usr_log_test"

    reset_rate_limiter()
    monkeypatch.setattr(settings, "rate_limit_original_per_min", 1)
    enforce_rate_limit(_User(), "original")  # 第一次放行
    with caplog.at_level(logging.WARNING, logger="zhixing.rate_limit"):
        with pytest.raises(AppError):
            enforce_rate_limit(_User(), "original")

    assert "rate_limited" in caplog.text
    assert "usr_log_test" in caplog.text
    assert "original" in caplog.text


# --------------------------------------------------------------------------- #
# T2：四个端点的 HTTP 行为（数据构造复用 factories / 真实 storage）
# --------------------------------------------------------------------------- #
from sqlalchemy import func, select  # noqa: E402

from app.core.storage import get_storage  # noqa: E402
from app.models.domain import Customer  # noqa: E402
from app.models.ops import AuditLog  # noqa: E402
from app.models.plan import PlanCheckin, PlanTask  # noqa: E402
from factories import make_plan, make_report  # noqa: E402


def _report_with_file(db, org_id: str):
    report, _revision = make_report(db, org_id)
    report.file_key = get_storage().save_bytes(
        b"%PDF-1.4\n% rate-limit test\n", prefix="reports", filename="rate-limit.pdf"
    )
    db.commit()
    return report


def _approved_plan_with_task(db, org_id: str):
    plan = make_plan(db, org_id, status="approved", with_task=True)
    task = db.scalars(select(PlanTask).where(PlanTask.plan_id == plan.id)).first()
    return plan, task


def _audit_count(db, action: str) -> int:
    return db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
    ) or 0


def _set_limit(monkeypatch, category: str, value: int) -> None:
    monkeypatch.setattr(settings, f"rate_limit_{category}_per_min", value)


def test_original_rate_limit_returns_429_and_no_extra_audit(client, db, org_id, monkeypatch):
    report = _report_with_file(db, org_id)
    _set_limit(monkeypatch, "original", 1)
    url = f"/api/v1/intake/reports/{report.id}/original"

    first = client.get(url)
    assert first.status_code == 200, first.text
    assert first.headers["content-type"].startswith("application/pdf")
    audits_after_first = _audit_count(db, "intake.view_original")

    second = client.get(url)
    assert second.status_code == 429, second.text
    assert second.headers["Retry-After"].isdigit()
    body = second.json()
    assert body["detail"]["code"] == "RATE_LIMITED"
    assert body["detail"]["detail"]["retry_after_s"] >= 1
    assert _audit_count(db, "intake.view_original") == audits_after_first, "429 不能写审计"


def test_checkin_rate_limit_returns_429_and_no_extra_rows(client, db, org_id, monkeypatch):
    plan, task = _approved_plan_with_task(db, org_id)
    _set_limit(monkeypatch, "checkin", 1)
    url = f"/api/v1/plans/{plan.id}/tasks/{task.id}/checkins"
    payload = {"checkin_date": "2026-09-08", "status": "done"}

    first = client.post(url, json=payload)
    assert first.status_code == 200, first.text
    rows_after_first = db.scalar(
        select(func.count()).select_from(PlanCheckin).where(PlanCheckin.plan_id == plan.id)
    )
    audits_after_first = _audit_count(db, "plan.checkin")

    second = client.post(url, json=payload)
    assert second.status_code == 429, second.text
    assert second.headers["Retry-After"].isdigit()
    db.expire_all()
    assert db.scalar(
        select(func.count()).select_from(PlanCheckin).where(PlanCheckin.plan_id == plan.id)
    ) == rows_after_first
    assert _audit_count(db, "plan.checkin") == audits_after_first, "429 不能写打卡审计"


def test_review_two_endpoints_share_one_bucket(client, db, org_id, monkeypatch):
    report, _revision = make_report(db, org_id)
    customer = db.get(Customer, report.customer_id)
    _set_limit(monkeypatch, "review", 1)

    trend = client.get(f"/api/v1/customers/{customer.id}/metric-trend")
    assert trend.status_code == 200, trend.text

    diff = client.get(f"/api/v1/customers/{customer.id}/review-diff")
    assert diff.status_code == 429, diff.text
    assert diff.json()["detail"]["code"] == "RATE_LIMITED"
    assert "items" not in diff.json()["detail"], "429 不能泄露复评数据"


def test_rate_limit_is_per_user(client, db, org_id, monkeypatch):
    report = _report_with_file(db, org_id)
    _set_limit(monkeypatch, "original", 1)
    url = f"/api/v1/intake/reports/{report.id}/original"

    assert client.get(url).status_code == 200
    assert client.get(url).status_code == 429

    # 换一个用户：同一个桶不应影响他
    other = client.get(url, headers={"X-User-Email": "consultant@example.com"})
    assert other.status_code == 200, other.text


def test_disabled_rate_limit_does_not_block(client, db, org_id, monkeypatch):
    report = _report_with_file(db, org_id)
    _set_limit(monkeypatch, "original", 1)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    url = f"/api/v1/intake/reports/{report.id}/original"

    for _ in range(5):
        assert client.get(url).status_code == 200


def test_unlisted_endpoint_is_not_rate_limited(client, db, org_id, monkeypatch):
    report, _revision = make_report(db, org_id)
    _set_limit(monkeypatch, "original", 1)
    url = f"/api/v1/intake/reports/{report.id}"

    for _ in range(5):
        assert client.get(url).status_code == 200


def test_role_denied_wins_over_rate_limit(client, db, org_id, monkeypatch):
    plan, task = _approved_plan_with_task(db, org_id)
    _set_limit(monkeypatch, "checkin", 1)
    url = f"/api/v1/plans/{plan.id}/tasks/{task.id}/checkins"
    headers = {"X-User-Email": "reviewer@example.com"}

    for _ in range(2):
        response = client.post(
            url,
            json={"checkin_date": "2026-09-08", "status": "done"},
            headers=headers,
        )
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "PERMISSION_DENIED"


def test_unknown_user_is_404_not_429(client, db, org_id, monkeypatch):
    _set_limit(monkeypatch, "original", 1)

    response = client.get(
        "/api/v1/intake/reports/rep_missing/original",
        headers={"X-User-Email": "nobody@example.com"},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "NOT_FOUND"
