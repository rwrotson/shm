class ShmError(Exception):
    """Base of the errors the server raises on purpose; the message is the API `detail`."""


class NotFoundError(ShmError):
    """The requested scene, preset slot or schedule entry does not exist."""


class InvalidInputError(ShmError):
    """The request is invalid for the scene or the library."""


class IdempotencyConflictError(ShmError):
    """A create key was already used with different schedule fields."""


class ServiceUnavailableError(ShmError):
    """The MQTT broker or a Zigbee group is not ready."""


class LibraryWriteError(ShmError):
    """The scene library could not be saved."""
