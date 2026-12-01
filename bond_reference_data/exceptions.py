class ReferenceDataError(RuntimeError):
    """Base class for reference-data failures."""


class ReferenceDataUnavailable(ReferenceDataError):
    """A complete calculation bundle cannot be produced."""


class SourceDataError(ReferenceDataError):
    """The upstream source returned invalid or incomplete data."""


class ConfigurationError(ReferenceDataError):
    """Local connection configuration is missing or unsafe."""
