"""Home Assistant-level tests: recognition from the device registry, the ZIP
step and options flow, and the VPP sensor's online/bundled switch."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant import config_entries, data_entry_flow
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.communal_grid.const import CONF_ZIP_CODE, DOMAIN
from custom_components.communal_grid.device_discovery import DeviceDiscovery
from custom_components.communal_grid.ha_identifiers import IdentifierTable


def _device(hass, domain, manufacturer, model, name, model_id=None):
    entry = MockConfigEntry(domain=domain)
    entry.add_to_hass(hass)
    kwargs = {"model_id": model_id} if model_id else {}
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(domain, name)},
        manufacturer=manufacturer, model=model, name=name, **kwargs,
    )


async def test_recognize_finds_directory_devices_by_integration(hass):
    _device(hass, "tplink", "TP-Link", "KP125M", "Lamp")
    _device(hass, "nest", "Google", "Thermostat", "Hallway")
    _device(hass, "tplink", "TP-Link", "HS999", "Unknown plug")
    _device(hass, "zha", "TP-Link", "KP125M", "Wrong integration")
    table = await hass.async_add_executor_job(IdentifierTable.load)
    discovery = DeviceDiscovery(hass, table)
    await discovery.scan()
    found = {d.name: d for d in discovery.recognize()}
    assert set(found) == {"Lamp", "Hallway"}
    assert [x["slug"] for x in found["Lamp"].ders] == ["tp-link-kasa-smart-plug-kp125m"]
    assert found["Lamp"].integration_domain == "tplink"
    assert len(found["Hallway"].ders) > 1


async def _start_flow_at_location(hass):
    with patch("custom_components.communal_grid.config_flow.OpenEIClient") as client:
        api = client.return_value
        api.validate_api_key = AsyncMock(return_value=None)
        api.get_utilities = AsyncMock(return_value=[{"utility_id": "u1", "name": "PG&E"}])
        api.get_rate_plans = AsyncMock(return_value=[{"label": "p1", "name": "E-TOU-C"}])
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "k"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"utility_selection": "u1"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"rate_plan_selection": "p1"})
    assert result["step_id"] == "location"
    return result


async def test_config_flow_zip_step(hass):
    result = await _start_flow_at_location(hass)
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ZIP_CODE: "9404"})
    assert bad["errors"] == {CONF_ZIP_CODE: "invalid_zip"}
    with patch("custom_components.communal_grid.async_setup_entry", return_value=True):
        done = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ZIP_CODE: "94040-1234"})
    assert done["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert done["options"] == {CONF_ZIP_CODE: "94040"}
    assert done["title"] == "PG&E - E-TOU-C"


async def test_config_flow_zip_is_optional(hass):
    result = await _start_flow_at_location(hass)
    with patch("custom_components.communal_grid.async_setup_entry", return_value=True):
        done = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert done["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert done["options"] == {}


async def test_options_flow_sets_and_clears_zip(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"utility_name": "PG&E"}, options={})
    entry.add_to_hass(hass)
    with patch("custom_components.communal_grid.async_setup_entry", return_value=True), \
         patch("custom_components.communal_grid.async_unload_entry", return_value=True):
        r = await hass.config_entries.options.async_init(entry.entry_id)
        r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_ZIP_CODE: "94040"})
        assert entry.options == {CONF_ZIP_CODE: "94040"}
        r = await hass.config_entries.options.async_init(entry.entry_id)
        r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_ZIP_CODE: ""})
        assert entry.options == {}


PROGRAM = {"slug": "battery-rewards", "name": "Battery Rewards", "operator": "Op", "logo_url": None,
           "summary": "S", "payment_types": ["bill_credit"], "device_category": "smart_plug",
           "enroll_url": "https://matcher.civilianpower.com/e/abc"}


async def _setup(hass, fetch):
    _device(hass, "tplink", "TP-Link", "KP125M", "Lamp")
    entry = MockConfigEntry(domain=DOMAIN, title="PG&E", options={CONF_ZIP_CODE: "94040"},
                            data={"api_key": "k", "utility_id": "u1", "utility_name": "PG&E",
                                  "rate_plan_id": "p1", "rate_plan_name": "E-TOU-C"})
    entry.add_to_hass(hass)
    # async_setup only registers the dashboard card, which needs a web server
    with patch("custom_components.communal_grid.async_setup", return_value=True), \
         patch("custom_components.communal_grid.PM_PUBLISHABLE_KEY", "pk_test_x"), \
         patch("custom_components.communal_grid.CommunalGridCoordinator._async_update_data",
               return_value={}), \
         patch("custom_components.communal_grid.program_match_coordinator.fetch_matches", fetch):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _vpp_state(hass):
    states = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith("vpp_matches")]
    assert len(states) == 1, [s.entity_id for s in hass.states.async_all("sensor")]
    return states[0]


async def test_vpp_sensor_uses_civilian_power_programs_when_online(hass):
    fetch = AsyncMock(return_value={"tp-link-kasa-smart-plug-kp125m": {
        "device": {"slug": "tp-link-kasa-smart-plug-kp125m", "category": "smart_plug"},
        "programs": [PROGRAM], "more_count": 0, "see_all_url": None}})
    await _setup(hass, fetch)
    args = fetch.await_args.args
    assert args[2:4] == ("94040", ["tp-link-kasa-smart-plug-kp125m"])
    state = _vpp_state(hass)
    assert state.attributes["source"] == "civilian_power"
    assert state.state == "1"
    assert state.attributes["matching_vpps"][0]["matching_devices"][0]["name"] == "Lamp"
    devices = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith("controllable_devices")][0]
    assert devices.attributes["recognized_count"] == 1


async def test_vpp_sensor_falls_back_to_bundled_registry_when_gateway_down(hass):
    from custom_components.communal_grid.program_matcher import ProgramMatcherError
    await _setup(hass, AsyncMock(side_effect=ProgramMatcherError("down")))
    assert _vpp_state(hass).attributes["source"] == "bundled"
