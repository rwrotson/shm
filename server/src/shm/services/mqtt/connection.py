"""The Paho client: broker events handed to asyncio, subscriptions and publishing."""

import asyncio
import json
from collections.abc import Callable
from functools import partial
from typing import Any
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from shm.core.env import EnvSettings
from shm.core.logs import get_logger

log = get_logger(__name__)

type MqttFactory = Callable[[], mqtt.Client]

# Paho's default backoff grows to 120 s, so lamps stay unreachable long after the broker is back.
RECONNECT_MAX_S = 5


def paho_client() -> mqtt.Client:
    """Create the broker client; a unique id keeps two instances from kicking each other off."""
    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=f"shm-api-{uuid4().hex[:8]}")
    client.reconnect_delay_set(1, RECONNECT_MAX_S)
    return client


class MqttConnection:
    """Own the Paho client and deliver its events on the asyncio event loop."""

    def __init__(self, env: EnvSettings, topics: list[str], client_factory: MqttFactory) -> None:
        self.env = env
        self._topics = topics
        self._client_factory = client_factory
        self._mqtt: mqtt.Client | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._on_connection: Callable[[bool], None] = lambda _connected: None
        self._on_report: Callable[[str, object], None] = lambda _topic, _report: None

    @property
    def connected(self) -> bool:
        """Whether the broker connection is up and subscribed."""
        return self._connected

    def start(
        self,
        *,
        connection: Callable[[bool], None],
        report: Callable[[str, object], None],
    ) -> None:
        """Register the event handlers and start Paho's network thread."""
        self._loop = asyncio.get_running_loop()
        self._on_connection = connection
        self._on_report = report
        client = self._client_factory()
        self._mqtt = client
        if self.env.mqtt_username:
            client.username_pw_set(self.env.mqtt_username, self.env.mqtt_password)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(self.env.mqtt_host, self.env.mqtt_port)
        client.loop_start()

    def stop_events(self) -> None:
        """Stop delivering broker events; later Paho callbacks are dropped."""
        self._loop = None
        self._connected = False

    async def disconnect(self) -> None:
        """Disconnect and join Paho's thread outside the event loop."""
        client, self._mqtt = self._mqtt, None
        if client:
            await asyncio.to_thread(self._disconnect, client)

    @staticmethod
    def _disconnect(client: mqtt.Client) -> None:
        try:
            client.disconnect()
        finally:
            client.loop_stop()

    def _dispatch(self, client: mqtt.Client, action: Callable[[], None]) -> None:
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._deliver, client, action)

    def _deliver(self, client: mqtt.Client, action: Callable[[], None]) -> None:
        if self._loop is not None and client is self._mqtt:
            action()

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            log.warning("MQTT connection refused: %s", reason)
            return
        self._dispatch(client, partial(self._subscribe, client))

    def _subscribe(self, client: mqtt.Client) -> None:
        for topic in self._topics:
            client.subscribe(topic)
        self._set_connected(connected=True)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        _reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        self._dispatch(client, partial(self._set_connected, connected=False))

    def _set_connected(self, *, connected: bool) -> None:
        if connected != self._connected:
            log.info("MQTT broker %s", "connected" if connected else "disconnected")
        self._connected = connected
        self._on_connection(connected)

    def _on_message(
        self,
        client: mqtt.Client,
        _userdata: object,
        message: mqtt.MQTTMessage,
    ) -> None:
        try:
            report = json.loads(message.payload)
        except UnicodeDecodeError, json.JSONDecodeError:
            log.warning("Invalid MQTT payload on %s", message.topic)
            return
        self._dispatch(client, partial(self._on_report, message.topic, report))

    def publish(self, topic: str, payload: dict[str, Any], *, qos: int, retain: bool) -> str | None:
        """Hand a command to Paho; return the error, or None when accepted."""
        client = self._mqtt
        if client is None:
            return "MQTT broker is unavailable"
        try:
            result = client.publish(topic, json.dumps(payload), qos=qos, retain=retain)
        except (OSError, ValueError) as error:
            return str(error)
        return None if result.rc == mqtt.MQTT_ERR_SUCCESS else mqtt.error_string(result.rc)
