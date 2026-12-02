import asyncio

import pytest

from app.services.turns import lease
from app.utils.loop_scoped import LoopScoped


@pytest.mark.integration
async def test_hold_renews_and_never_clobbers_a_foreign_holder(redis_client, monkeypatch):
    monkeypatch.setattr(lease, "cache", LoopScoped(lambda: redis_client))
    monkeypatch.setattr(lease, "LEASE_TTL_S", 1)
    renewed = asyncio.Event()
    refresh = lease.refresh

    async def observed_refresh(*args, **kwargs):
        result = await refresh(*args, **kwargs)
        renewed.set()
        return result

    monkeypatch.setattr(lease, "refresh", observed_refresh)
    async with asyncio.timeout(5):
        async with lease.hold(10) as owned:
            assert owned
            await renewed.wait()
            assert await redis_client.ttl(lease.lease_key(10)) > 0
            assert not await lease.acquire(10, "competitor")
            await redis_client.set(lease.lease_key(10), "replacement", ex=10)
    assert await redis_client.get(lease.lease_key(10)) == "replacement"
