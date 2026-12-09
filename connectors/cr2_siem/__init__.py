"""CDE CR2 SIEM Kafka connector package."""

from cr2_siem.producer import CR2KafkaConfig, CR2KafkaProducer, DeliveryResult
from cr2_siem.schema import ALLOWED_LOG_TYPES, CR2LogEvent, MAX_EVENT_BYTES

__all__ = [
    "ALLOWED_LOG_TYPES",
    "CR2KafkaConfig",
    "CR2KafkaProducer",
    "CR2LogEvent",
    "DeliveryResult",
    "MAX_EVENT_BYTES",
]
