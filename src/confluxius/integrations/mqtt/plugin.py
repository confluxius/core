"""Protocol plugin that provides the "mqtt" adapter."""

from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.plugin_api import BrokerSettings, CommunicationError, Link, ProtocolAdapter


class MqttAdapter(ProtocolAdapter):
    def client(self, adapter: str, link: Link) -> object:
        raise CommunicationError("not_transactional")

    def broker(self, adapter: str, settings: BrokerSettings) -> MqttProtocol:
        if adapter != "mqtt":
            raise ValueError("unknown adapter")
        return MqttProtocol(settings)
