"""Run real evaluation, apply gates and sensor updates with synthetic states."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.benni_climate_policy import const as c


@pytest.fixture
def climate(monkeypatch):
    sim = SimpleNamespace(now=datetime(2026, 12, 28, 1), window="closed")
    ha = Mock()
    ha.callback = lambda fn: fn
    ha.dt.now = lambda: sim.now
    ha.Entity = type("Entity", (), {})
    ha.SensorEntity = type("SensorEntity", (), {})
    for name in (
        "config_entries",
        "const",
        "core",
        "helpers.event",
        "helpers.entity",
        "helpers.entity_platform",
        "util",
        "components.sensor",
    ):
        monkeypatch.setitem(sys.modules, f"homeassistant.{name}", ha)

    def load(name):
        key = f"{c.__package__}.{name}"
        spec = spec_from_file_location(key, Path(c.__file__).with_name(f"{name}.py"))
        module = module_from_spec(spec)
        monkeypatch.setitem(sys.modules, key, module)
        spec.loader.exec_module(module)
        return module

    coordinator = load("coordinator")
    load("entity")
    sim.sensors = load("sensor")
    weather = SimpleNamespace(
        floor_slab_tomorrow_temperature=None,
        feels_like_temperature=None,
        forecast_temperature=None,
    )
    coordinator.WeatherResolver = Mock(
        return_value=SimpleNamespace(async_resolve=AsyncMock(return_value=weather))
    )
    states = {}
    options = {c.CONF_APPLY_ACTIVE: True, c.CONF_STARTUP_BLOCK_SECONDS: 0}

    def set_state(key, value, **attributes):
        entity = f"sensor.synthetic_{key}"
        options[key] = entity
        states[entity] = SimpleNamespace(state=value, attributes=attributes)

    def set_room(value):
        for zone in c.HEATING_ZONES:
            set_state(c.CONF_ZONE_TEMPERATURE.format(zone=zone), str(value))

    set_state(c.CONF_CONTEXT_DAY_STATE, "early_night")
    set_state(c.CONF_OUTDOOR_TEMPERATURE, "4")
    set_state(c.CONF_SYSTEM_READY, "on")
    set_room(20)
    for zone in c.HEATING_ZONES:
        set_state(
            c.CONF_ZONE_THERMOSTAT.format(zone=zone),
            "heat",
            temperature=18,
            hvac_modes=["heat", "off"],
        )

    async def service_call(domain, service, data, *, target, blocking):
        state = states[target["entity_id"]]
        state.attributes.update(data)
        state.state = data.get("hvac_mode", state.state)

    hass = SimpleNamespace(
        states=states, services=SimpleNamespace(async_call=service_call)
    )
    coord = coordinator.ClimatePolicyCoordinator(
        hass, SimpleNamespace(data={}, options=options)
    )
    coord._ha_started = True
    coord._living_area_windows = lambda: (
        coordinator.window_state_from_master_value(sim.window),
    )

    def evaluate(seconds=0, apply=True):
        sim.now += timedelta(seconds=seconds)
        result = asyncio.run(coord.async_evaluate(auto_apply=apply))
        return [result.zone(z) for z in c.HEATING_ZONES]

    sim.coord = coord
    sim.set = set_state
    sim.room = set_room
    sim.evaluate = evaluate
    return sim


@pytest.mark.parametrize("duration", [14, 3600])
@pytest.mark.parametrize("heating", [True, False])
def test_airing_keeps_existing_demand_only(climate, duration, heating):
    climate.room(20 if heating else 22)
    expected = "spar" if heating else "off"
    assert all(p.profile == expected for p in climate.evaluate())
    climate.room(21)
    climate.window = "open"
    opened = climate.evaluate(1)
    assert all(
        p.profile == "off" and p.reason == "window_blocks_heating" for p in opened
    )
    assert all(p.apply_status == ("applied" if heating else "skipped") for p in opened)
    climate.window = "closed"
    closed = climate.evaluate(duration)
    assert all(p.profile == expected for p in closed)
    if heating:
        assert all(p.apply_status == "applied" and p.heat_demand for p in closed)
    else:
        assert all(
            p.indoor_heat_demand_reason == "indoor_hysteresis_holds_off" for p in closed
        )


@pytest.mark.parametrize("stop", ["sleep", "warm", "far", "mild"])
def test_real_stop_during_airing_resets_demand(climate, stop):
    assert all(p.profile == "spar" for p in climate.evaluate())
    climate.window = "open"
    climate.room(22.4 if stop == "warm" else 21)
    if stop == "sleep":
        climate.set(c.CONF_CONTEXT_BIO, "sleep")
    if stop == "far":
        climate.set(c.CONF_CONTEXT_PRESENCE_BAND, "far")
    if stop == "mild":
        climate.set(c.CONF_OUTDOOR_TEMPERATURE, "16")
    blocked = climate.evaluate(1)
    assert all(p.profile == "off" for p in blocked)
    if stop == "sleep":
        assert all(p.reason == "bio_sleep_forces_off" for p in blocked)
    climate.room(21)
    climate.set(c.CONF_CONTEXT_BIO, "awake")
    climate.set(c.CONF_CONTEXT_PRESENCE_BAND, "home")
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "4")
    climate.window = "closed"
    assert all(
        p.indoor_heat_demand_reason == "indoor_hysteresis_holds_off"
        for p in climate.evaluate(14)
    )


def test_startup_unknown_window_does_not_seed_off(climate):
    climate.window = "unknown"
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "unavailable")
    climate.room("unknown")
    assert all(
        p.reason == "window_blocks_heating" for p in climate.evaluate(apply=False)
    )
    climate.window = "closed"
    climate.room(21)
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "4")
    started = climate.evaluate(100)
    assert all(
        p.indoor_heat_demand_reason == "indoor_hysteresis_initial_allows_heat"
        for p in started
    )
    assert all(p.profile == "spar" and p.apply_status == "applied" for p in started)


def test_missing_outdoor_allows_only_night_fallback_with_external_readiness(climate):
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "unknown")
    climate.set(c.CONF_SYSTEM_READY, "off")
    assert all(p.apply_block_reason == "system_not_ready" for p in climate.evaluate())
    climate.set(c.CONF_SYSTEM_READY, "on")
    assert all(
        p.apply_status == "applied" and p.raw_target_temperature == 21
        for p in climate.evaluate(1)
    )
    assert climate.coord.zone_plan(c.ZONE_BATHROOM).apply_status == "blocked"
    climate.set(c.CONF_CONTEXT_DAY_STATE, "afternoon")
    assert all(p.apply_status == "blocked" for p in climate.evaluate(1))


def test_running_boost_ends_by_late_evening_and_does_not_restart_at_night(climate):
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "0")
    climate.set(c.CONF_CONTEXT_DAY_STATE, "evening")
    assert all(p.is_boost_active for p in climate.evaluate(apply=False))
    climate.set(c.CONF_CONTEXT_DAY_STATE, "late_evening")
    assert all(
        p.profile == "komfort" and not p.is_boost_active
        for p in climate.evaluate(1, apply=False)
    )
    assert not any(climate.coord._boost_until.values())
    climate.set(c.CONF_CONTEXT_DAY_STATE, "early_night")
    assert all(
        p.profile == "spar" and p.raw_target_temperature == 21
        for p in climate.evaluate(1, apply=False)
    )
    assert not any(climate.coord._boost_until.values())
    climate.set(c.CONF_OUTDOOR_TEMPERATURE, "16")
    assert all(
        p.reason == "effective_temperature_above_off_threshold"
        for p in climate.evaluate(1, apply=False)
    )


@pytest.mark.parametrize("manual", [False, True])
def test_only_changed_final_sensor_state_is_published(climate, manual):
    sensor = climate.sensors.ZoneModeSensor(climate.coord, c.ZONE_LIVING)
    writes = []
    sensor.async_write_ha_state = lambda: writes.append(
        (sensor.native_value, sensor.extra_state_attributes)
    )
    asyncio.run(sensor.async_added_to_hass())
    climate.set(c.CONF_SYSTEM_READY, "off")

    def refresh():
        climate.now += timedelta(seconds=1)
        if manual:
            asyncio.run(climate.coord.async_apply(manual=True, dry_run=False))
        else:
            climate.evaluate()

    refresh()
    refresh()
    assert len(writes) == 1
    assert writes[0][1]["apply_status"] == "blocked"
    assert writes[0][1]["apply_block_reason"] == "system_not_ready"
    climate.set(c.CONF_SYSTEM_READY, "on")
    refresh()
    assert len(writes) == 2
    assert writes[-1][1]["apply_status"] == "applied"
    refresh()
    refresh()
    assert len(writes) == 3
    assert writes[-1][1]["apply_block_reason"] == "plan_unchanged"
    assert writes[-1][1]["last_applied"] == writes[-2][1]["last_applied"]
