"""Errors whose message can be shown to the person running the Actor."""


class ActorError(Exception):
    """An expected failure. The message is safe to show and never contains secrets."""


class ConfigurationError(ActorError):
    """The Actor itself is not set up correctly (publisher side)."""


class InputError(ActorError):
    """The run input is incomplete or contradictory."""


class RegisterError(ActorError):
    """The EUIPO service refused a request or could not be reached."""


class QuotaError(RegisterError):
    """The request quota of the EUIPO service is used up for now."""


class NotFoundError(RegisterError):
    """The requested design or image does not exist."""
