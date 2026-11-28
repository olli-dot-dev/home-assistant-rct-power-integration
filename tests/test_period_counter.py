"""Tests for the reset detection of the day, month and year counters."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.rct_power.lib.period_counter import (
    PeriodCounterExtraStoredData,
    RctPowerPeriodCounterSensorEntity,
    is_counter_reset,
)


@pytest.mark.parametrize(
    ("previous_counter", "counter", "previous_total", "total"),
    [
        # no new energy
        (3308.8, 3308.8, 8848801.0, 8848801.0),
        # production during the day
        (2382.5, 3191.2, 8850000.0, 8850808.0),
        # standby consumption at night makes counter and total go down
        (-2.2, -9.8, 8853086.0, 8853079.0),
        (130372.4, 130364.8, 8853086.0, 8853079.0),
        # the counter crosses zero in the morning
        (-212.3, 8.5, 8852000.0, 8852221.0),
        # float32 rounding of the total
        (100.0, 100.4, 8853086.0, 8853087.0),
    ],
)
def test_no_reset(
    previous_counter: float, counter: float, previous_total: float, total: float
) -> None:
    assert not is_counter_reset(previous_counter, counter, previous_total, total)


@pytest.mark.parametrize(
    ("previous_counter", "counter", "previous_total", "total"),
    [
        # day counter at the inverter's midnight, total unchanged
        (3308.8, 0.0, 8848801.0, 8848801.0),
        # reset followed by some standby consumption before the next reading
        (4285.0, -2.2, 8853088.0, 8853086.0),
        # a day without net production ends below zero
        (-300.0, 0.0, 8853000.0, 8853000.0),
        # month counter at the inverter's new month
        (130374.5, 0.0, 8853088.0, 8853088.0),
        # Home Assistant was stopped across the reset
        (4285.0, -15.0, 8853088.0, 8853073.0),
    ],
)
def test_reset(
    previous_counter: float, counter: float, previous_total: float, total: float
) -> None:
    assert is_counter_reset(previous_counter, counter, previous_total, total)


def test_extra_stored_data_round_trip() -> None:
    data = PeriodCounterExtraStoredData(counter=-2.2, total=8853086.0)
    assert PeriodCounterExtraStoredData.from_dict(data.as_dict()) == data


@pytest.mark.parametrize(
    "restored", [{}, {"counter": "x", "total": 1.0}, {"counter": 1.0}]
)
def test_extra_stored_data_invalid(restored: dict[str, Any]) -> None:
    assert PeriodCounterExtraStoredData.from_dict(restored) is None


class _FakeCounterEntity(RctPowerPeriodCounterSensorEntity):
    """The entity with the API responses replaced by plain values."""

    def __init__(self) -> None:
        self.entity_description = SimpleNamespace(  # type: ignore[assignment]
            total_object_name="energy.e_ac_total", last_reset=None
        )
        self.object_infos = [SimpleNamespace(object_id=1)]  # type: ignore[list-item]
        self.counter: float | None = None
        self.total: float | None = None

    def get_valid_api_response_value_by_id(self, object_id, default=None):  # type: ignore[override]
        return self.counter

    def get_valid_api_response_value_by_name(self, object_name, default=None):  # type: ignore[override]
        return self.total

    def read(self, counter: float | None, total: float | None) -> None:
        self.counter = counter
        self.total = total
        self._check_for_reset()


def test_last_reset_is_set_on_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 11, 26, 21, 58, 48, tzinfo=UTC)
    monkeypatch.setattr(
        "custom_components.rct_power.lib.period_counter.dt_util.utcnow", lambda: now
    )
    entity = _FakeCounterEntity()

    entity.read(3308.8, 8848801.0)
    entity.read(3308.8, 8848801.0)
    assert entity.last_reset is None

    entity.read(0.0, 8848801.0)
    assert entity.last_reset == now

    # the night after the reset is not a new one
    entity._attr_last_reset = None
    entity.read(-2.2, 8848799.0)
    entity.read(-9.8, 8848791.0)
    assert entity.last_reset is None


def test_unavailable_readings_are_skipped() -> None:
    entity = _FakeCounterEntity()

    entity.read(3308.8, 8848801.0)
    entity.read(None, 8848801.0)
    entity.read(3308.8, None)
    assert entity.extra_restore_state_data == PeriodCounterExtraStoredData(
        counter=3308.8, total=8848801.0
    )
    assert entity.last_reset is None


def test_reset_while_stopped_is_detected_from_restored_readings() -> None:
    entity = _FakeCounterEntity()
    entity._last_counter = 4285.0
    entity._last_total = 8853088.0

    entity.read(-15.0, 8853073.0)
    assert entity.last_reset is not None
