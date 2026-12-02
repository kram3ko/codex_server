"""Async Redis clients, one per event loop: a connection belongs to the loop that opened it."""

from functools import partial

from app.services.cache.client import build_cache
from app.utils.loop_scoped import LoopScoped

cache = LoopScoped(build_cache)
binary_cache = LoopScoped(partial(build_cache, decode_responses=False))
