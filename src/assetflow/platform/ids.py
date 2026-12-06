"""ID generation: UUIDv7 (time-ordered) where the runtime supports it."""

import sys
import uuid

if sys.version_info >= (3, 14):
    from uuid import uuid7 as new_id
else:  # Python 3.13: not time-ordered; the DB default uuidv7() is the primary source of IDs

    def new_id() -> uuid.UUID:
        return uuid.uuid4()


__all__ = ["new_id"]
