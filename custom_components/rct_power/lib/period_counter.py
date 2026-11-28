"""Energy counters that the inverter resets every day, month or year."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Self

from homeassistant.components.sensor import ATTR_LAST_RESET
from homeassistant.core import callback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .entity import RctPowerSensorEntity

# How far, in Wh, a period counter may move differently from its total counter
# between two readings without that counting as a reset. Covers the rounding
# of the float32 values the inverter sends.
RESET_TOLERANCE = 50.0


def is_counter_reset(
    previous_counter: float,
    counter: float,
    previous_total: float,
    total: float,
) -> bool:
    """Tell whether a period counter was reset between two readings.

    Between two readings a period counter changes by the same amount as the
    inverter's total counter. This also holds at night, when the inverter's own
    consumption makes both of them go down, which is why a falling value alone
    does not mean a reset. A reset breaks the link: the counter jumps back to
    about zero while the total carries on, so afterwards the counter holds no
    more than the energy since the previous reading.
    """
    counter_delta = counter - previous_counter
    total_delta = total - previous_total

    return (
        abs(counter_delta - total_delta) > RESET_TOLERANCE
        and abs(counter) <= abs(total_delta) + RESET_TOLERANCE
    )


@dataclass
class PeriodCounterExtraStoredData(ExtraStoredData):
    """The last readings, to detect a reset that happened while HA was stopped."""

    counter: float | None
    total: float | None

    def as_dict(self) -> dict[str, Any]:
        return {"counter": self.counter, "total": self.total}

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> Self | None:
        try:
            counter = restored["counter"]
            total = restored["total"]
            return cls(
                counter=None if counter is None else float(counter),
                total=None if total is None else float(total),
            )
        except KeyError, TypeError, ValueError:
            return None


class RctPowerPeriodCounterSensorEntity(RctPowerSensorEntity, RestoreEntity):
    """A day, month or year counter with state class total and last_reset.

    The inverter resets these counters on its own clock, which need not match
    the time zone of Home Assistant, so the reset is detected from the values
    instead of being derived from the calendar.
    """

    _last_counter: float | None = None
    _last_total: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        if (last_state := await self.async_get_last_state()) is not None and (
            last_reset := last_state.attributes.get(ATTR_LAST_RESET)
        ):
            self._attr_last_reset = dt_util.parse_datetime(str(last_reset))

        if (last_extra_data := await self.async_get_last_extra_data()) is not None and (
            restored := PeriodCounterExtraStoredData.from_dict(
                last_extra_data.as_dict()
            )
        ) is not None:
            self._last_counter = restored.counter
            self._last_total = restored.total

        # the coordinators already hold the first readings at this point
        self._check_for_reset()

    @property
    def extra_restore_state_data(self) -> PeriodCounterExtraStoredData:
        return PeriodCounterExtraStoredData(
            counter=self._last_counter, total=self._last_total
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._check_for_reset()
        super()._handle_coordinator_update()

    def _check_for_reset(self) -> None:
        total_object_name = self.entity_description.total_object_name
        if total_object_name is None:
            return

        counter = self.get_valid_api_response_value_by_id(
            self.object_infos[0].object_id
        )
        total = self.get_valid_api_response_value_by_name(total_object_name)
        if not isinstance(counter, (int, float)) or not isinstance(total, (int, float)):
            return

        if (
            self._last_counter is not None
            and self._last_total is not None
            and is_counter_reset(
                previous_counter=self._last_counter,
                counter=float(counter),
                previous_total=self._last_total,
                total=float(total),
            )
        ):
            self._attr_last_reset = dt_util.utcnow()

        self._last_counter = float(counter)
        self._last_total = float(total)
