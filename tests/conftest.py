"""Shared fixtures. Tests in test_ha_*.py need pytest-homeassistant-custom-component;
test_matching.py needs only pytest."""
import pytest

try:
    import pytest_homeassistant_custom_component  # noqa: F401
except ImportError:  # plain pytest: skip the Home Assistant tests
    collect_ignore_glob = ["test_ha_*.py"]
else:
    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(enable_custom_integrations, hass):
        # The integration depends on frontend + http for its dashboard card;
        # mark them loaded so config-flow tests don't start a web server.
        hass.config.components.update({"frontend", "http"})
        yield
