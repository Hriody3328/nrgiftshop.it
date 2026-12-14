"""plan-005 V19 / T36: the DB rate limiter is atomic, survives cache culling and prunes."""

import threading
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.db import connection, transaction
from django.utils import timezone

from apps.core import ratelimit, tick_registry
from apps.core.models import RateBucket


def hit(key="1.2.3.4", scope="checkout", limit=3, window=600):
    return ratelimit.hit(scope, key, limit=limit, window_seconds=window)


@pytest.mark.django_db(transaction=True)
def test_counts_up_and_refuses_over_the_limit():
    results = [hit(limit=3) for _ in range(5)]
    assert [r.allowed for r in results] == [True, True, True, False, False]
    assert [r.count for r in results] == [1, 2, 3, 4, 5]
    assert results[0].retry_after == 0 and 1 <= results[3].retry_after <= 600
    assert not results[3] and results[0]  # truthy when allowed


@pytest.mark.django_db(transaction=True)
def test_scopes_and_keys_are_separate():
    for _ in range(3):
        hit(key="a", scope="s1", limit=3)
    assert hit(key="a", scope="s1", limit=3).allowed is False
    assert hit(key="b", scope="s1", limit=3).allowed is True
    assert hit(key="a", scope="s2", limit=3).allowed is True


@pytest.mark.django_db(transaction=True)
def test_the_stored_key_is_a_hash_not_the_raw_value():
    hit(key="203.0.113.9")
    row = RateBucket.objects.get()
    assert len(row.key) == 64 and "203" not in row.key


@pytest.mark.django_db(transaction=True)
def test_a_new_window_starts_a_new_count(monkeypatch):
    start = timezone.now().replace(microsecond=0)
    monkeypatch.setattr(ratelimit.timezone, "now", lambda: start)
    assert hit(window=60).count in (1,)
    monkeypatch.setattr(ratelimit.timezone, "now", lambda: start + timedelta(seconds=61))
    assert hit(window=60).count == 1
    assert RateBucket.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_twenty_parallel_hits_count_exactly_twenty():
    results = []
    errors = []
    lock = threading.Lock()
    barrier = threading.Barrier(20)

    def worker():
        try:
            barrier.wait()
            r = hit(limit=1000, window=3600)
            with lock:
                results.append(r.count)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(results) == list(range(1, 21))
    assert RateBucket.objects.get().count == 20


@pytest.mark.django_db(transaction=True)
def test_counter_survives_cache_culling(settings):
    """allauth's cache can be culled; the limiter table cannot."""
    cache.clear()
    hit(key="ip-1", limit=100)
    for i in range(1000):
        cache.set(f"noise-{i}", i)
    cache.clear()  # even a full flush of the cache backend
    assert hit(key="ip-1", limit=100).count == 2


@pytest.mark.django_db(transaction=True)
def test_cache_max_entries_is_raised(settings):
    from django.conf import settings as dj

    assert dj.CACHES["default"]["OPTIONS"]["MAX_ENTRIES"] == 100000


@pytest.mark.django_db
def test_refuses_to_run_inside_a_transaction():
    with transaction.atomic(), pytest.raises(RuntimeError):
        hit()


@pytest.mark.django_db(transaction=True)
def test_bad_arguments():
    with pytest.raises(ValueError):
        hit(limit=0)
    with pytest.raises(ValueError):
        hit(window=0)


@pytest.mark.django_db(transaction=True)
def test_check_all_hits_every_scope_and_returns_the_refused_one():
    scopes = [
        ratelimit.Scope("ip", "9.9.9.9", 10, 600),
        ratelimit.Scope("session", "sess", 2, 600),
    ]
    assert ratelimit.check_all(scopes).allowed
    assert ratelimit.check_all(scopes).allowed
    result = ratelimit.check_all(scopes)
    assert result.allowed is False and result.limit == 2 and result.retry_after > 0
    # the other counter was hit too (3 calls)
    assert hit(key="9.9.9.9", scope="ip", limit=10).count == 4
    assert ratelimit.check_all([]).allowed


@pytest.mark.django_db(transaction=True)
def test_prune_deletes_only_old_rows():
    now = timezone.now()
    RateBucket.objects.create(key="a" * 64, window_start=now - timedelta(days=3), count=1)
    RateBucket.objects.create(key="b" * 64, window_start=now - timedelta(days=1), count=1)
    assert ratelimit.prune() == "deleted 1"
    assert list(RateBucket.objects.values_list("key", flat=True)) == ["b" * 64]


def test_prune_is_registered_as_a_tick_task():
    from django.apps import apps

    saved = dict(tick_registry._tasks)
    try:
        tick_registry._tasks.clear()
        apps.get_app_config("core").ready()
        task = tick_registry.get_task("prune_ratebuckets")
        assert task is not None and task.func is ratelimit.prune
        assert task.max_age > task.every
    finally:
        tick_registry._tasks.clear()
        tick_registry._tasks.update(saved)
