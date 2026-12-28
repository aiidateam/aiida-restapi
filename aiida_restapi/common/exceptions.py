"""Common exception classes."""


class QueryBuilderException(Exception):
    """Exception raised for errors during QueryBuilder execution."""


class JsonApiException(Exception):
    """Base exception for JSON:API related errors."""


class SchemaNotSupported(Exception):
    """Exception raised when a node type does not support a particular schema type."""


class InvalidRequestError(Exception):
    """Exception raised when request data is invalid for an API endpoint."""


class ConfigurationConflict(Exception):
    """A configuration presence precondition did not match."""


class ComputerConflict(Exception):
    """A computer operation conflicts with existing AiiDA data."""


class CodeConflict(Exception):
    """A Code label conflicts with an existing Code."""


class GroupConflict(Exception):
    """A group operation conflicts with existing AiiDA data."""


class NodeDeletionConflict(Exception):
    """A node deletion no longer matches the confirmed preview."""


class ProfileUnavailable(Exception):
    """Exception raised when a requested profile is not served by the API."""


class RestartUnavailable(Exception):
    """The ASGI host does not provide a restart capability."""


class RestartConflict(Exception):
    """A server restart has already been requested."""
