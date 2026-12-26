import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        result = {
            "time": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        for key in (
            "request_id",
            "method",
            "path",
            "status",
            "elapsed_ms",
            "error_type",
            "dependency",
            "cache_scope",
            "cache_event",
            "limit_scope",
        ):
            if hasattr(record, key):
                result[key] = getattr(record, key)
        return json.dumps(result, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("edugraph")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
