"""
Simple in-memory caching for RushRank API.

Provides a lightweight cache for read-heavy endpoints like chapters and tags.
"""

import time
from typing import Any, Optional, Dict


class SimpleCache:
    """
    Simple in-memory cache with TTL (time-to-live).
    
    Not suitable for multi-process deployments - use Redis instead in production.
    """
    
    def __init__(self, default_ttl: int = 300):
        """
        Initialize cache.
        
        Args:
            default_ttl: Default time-to-live in seconds (default 5 minutes)
        """
        self._cache: Dict[str, tuple[Any, float]] = {}
        self._default_ttl = default_ttl
    
    def get(self, key: str) -> Optional[Any]:
        """
        Get a value from cache.
        
        Returns None if key doesn't exist or has expired.
        """
        if key not in self._cache:
            return None
        
        value, expires_at = self._cache[key]
        
        if time.time() > expires_at:
            # Expired - remove and return None
            del self._cache[key]
            return None
        
        return value
    
    def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """
        Set a value in cache.
        
        Args:
            key: Cache key
            value: Value to cache
            ttl: Time-to-live in seconds (uses default if not specified)
        """
        ttl = ttl if ttl is not None else self._default_ttl
        expires_at = time.time() + ttl
        self._cache[key] = (value, expires_at)
    
    def delete(self, key: str) -> bool:
        """
        Delete a key from cache.
        
        Returns True if key existed, False otherwise.
        """
        if key in self._cache:
            del self._cache[key]
            return True
        return False
    
    def invalidate_prefix(self, prefix: str) -> int:
        """
        Invalidate all keys starting with a prefix.
        
        Returns the number of keys invalidated.
        """
        keys_to_delete = [k for k in self._cache.keys() if k.startswith(prefix)]
        for key in keys_to_delete:
            del self._cache[key]
        return len(keys_to_delete)
    
    def clear(self) -> None:
        """Clear all cached values."""
        self._cache.clear()
