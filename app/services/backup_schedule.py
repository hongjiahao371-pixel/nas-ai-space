"""Weekly backup plans use civil time in an explicit IANA timezone."""
import os
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


def deployment_timezone():
    name = os.environ.get('TZ', 'UTC')
    try:
        ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return 'UTC'
    return name


class BackupSchedule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['installation', 'off', 'calendar'] = 'installation'
    weekdays: list[StrictInt] = Field(default_factory=lambda: list(range(1, 8)), min_length=1, max_length=7)
    start: str = Field(default='02:00', pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')
    end: str = Field(default='06:00', pattern=r'^(?:[01]\d|2[0-3]):[0-5]\d$')
    repeat_minutes: int = Field(default=0, ge=0, le=1439, strict=True)
    timezone: str = Field(default_factory=deployment_timezone, min_length=1, max_length=100)

    @field_validator('weekdays')
    @classmethod
    def check_weekdays(cls, days):
        if any(day < 1 or day > 7 for day in days) or len(set(days)) != len(days):
            raise ValueError('执行日应在周一到周日之间且不能重复')
        return sorted(days)

    @field_validator('timezone')
    @classmethod
    def check_timezone(cls, name):
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError('请选择有效的时区，例如 Asia/Shanghai') from exc
        return name

    @model_validator(mode='after')
    def check_window(self):
        if self.repeat_minutes and self.end < self.start:
            raise ValueError('当天结束时间应晚于或等于首次备份时间')
        return self

    def _minutes(self):
        start, end = (time.fromisoformat(value) for value in (self.start, self.end))
        first = start.hour * 60 + start.minute
        last = end.hour * 60 + end.minute if self.repeat_minutes else first
        return first, last

    def slot_at(self, instant):
        if self.mode != 'calendar':
            return None
        local = instant.astimezone(ZoneInfo(self.timezone))
        minute = local.hour * 60 + local.minute
        start, end = self._minutes()
        if (local.fold or local.isoweekday() not in self.weekdays or not start <= minute <= end
                or self.repeat_minutes and (minute - start) % self.repeat_minutes):
            return None
        return local.replace(second=0, microsecond=0)

    def next_after(self, instant):
        return self._occurrence(instant, forward=True)

    def previous_at_or_before(self, instant):
        return self._occurrence(instant, forward=False)

    def _occurrence(self, instant, *, forward):
        if self.mode != 'calendar':
            return None
        zone = ZoneInfo(self.timezone)
        local = instant.astimezone(zone)
        start, end = self._minutes()
        step = self.repeat_minutes or 1440
        # Two weeks includes the next chosen day if this week's only time is skipped at DST.
        for offset in range(15):
            day = local.date() + timedelta(days=offset if forward else -offset)
            if day.isoweekday() not in self.weekdays:
                continue
            last = start + (end - start) // step * step
            if forward:
                first = start
                if not offset:
                    elapsed = local.hour * 60 + local.minute - start
                    first += max(0, elapsed // step + 1) * step
                minutes = range(first, last + 1, step)
            else:
                if not offset and not local.fold:
                    elapsed = local.hour * 60 + local.minute - start
                    last = min(last, start + elapsed // step * step)
                minutes = range(last, start - 1, -step)
            for minute in minutes:
                candidate = datetime.combine(day, time(minute // 60, minute % 60), zone)
                if (candidate.timestamp() > instant.timestamp()) != forward:
                    continue
                if candidate.astimezone(timezone.utc).astimezone(zone) == candidate:
                    return candidate
        return None
