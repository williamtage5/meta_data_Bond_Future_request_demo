"""Public API for the Basis/IRR low-frequency reference-data component."""

from .exceptions import ConfigurationError, ReferenceDataError, ReferenceDataUnavailable, SourceDataError
from .models import CalculationBundle

__all__ = ["CalculationBundle", "ConfigurationError", "ReferenceDataError",
           "ReferenceDataRepository", "ReferenceDataUnavailable", "Settings",
           "SourceDataError", "build_repository", "get_calculation_bundle", "load_settings"]


def __getattr__(name):
    # Keep model and adapter imports independent of YAML configuration.
    if name in {"Settings", "load_settings"}:
        from .config import Settings, load_settings
        return {"Settings": Settings, "load_settings": load_settings}[name]
    if name in {"ReferenceDataRepository", "build_repository"}:
        from .repository import ReferenceDataRepository, build_repository
        return {"ReferenceDataRepository": ReferenceDataRepository, "build_repository": build_repository}[name]
    raise AttributeError(name)


def get_calculation_bundle(future_code, as_of, capital_rate=None, *, repository=None):
    """Read the current batch; pass a long-lived repository for repeated calls."""
    from .repository import build_repository
    repo = repository or build_repository()
    return repo.get_calculation_bundle(future_code, as_of, capital_rate)
