from datetime import datetime, timezone
import unittest

from pydantic import ValidationError

from app.services.backup_schedule import BackupSchedule


class BackupScheduleTests(unittest.TestCase):
    def test_weekdays_and_inclusive_window(self):
        plan = BackupSchedule(mode='calendar', timezone='Asia/Shanghai', weekdays=[5, 1],
                              start='09:30', end='10:31', repeat_minutes=30)
        self.assertEqual(plan.weekdays, [1, 5])
        for when, due in [('01:29', False), ('01:30', True), ('02:00', True), ('02:30', True),
                          ('02:31', False), ('03:00', False)]:
            instant = datetime.fromisoformat('2026-12-04T' + when + ':22+00:00')
            self.assertEqual(plan.slot_at(instant) is not None, due)
        close = datetime.fromisoformat('2026-12-04T02:30:55+00:00')
        self.assertEqual(plan.next_after(close).isoformat(), '2026-12-07T09:30:00+08:00')
        self.assertEqual(plan.previous_at_or_before(close).isoformat(), '2026-12-04T10:30:00+08:00')
        self.assertIsNone(plan.slot_at(datetime.fromisoformat('2026-12-05T01:30:00+00:00')))

    def test_once_midnight_and_invalid_settings(self):
        plan = BackupSchedule(mode='calendar', timezone='Pacific/Auckland', start='00:00', weekdays=[1])
        self.assertIsNotNone(plan.slot_at(datetime.fromisoformat('2026-12-06T11:00:39+00:00')))
        self.assertIsNone(plan.slot_at(datetime.fromisoformat('2026-12-06T11:01:00+00:00')))
        for args in ({'weekdays': []}, {'weekdays':[0]}, {'weekdays':[True]}, {'weekdays':[4,4]}, {'start':'24:00'},
                     {'repeat_minutes':-1}, {'repeat_minutes':1440}, {'repeat_minutes':.5},
                     {'start':'18:00','end':'12:00','repeat_minutes':5}, {'timezone':'Missing/Example'}):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                BackupSchedule(**args)
        for mode in ('installation','off'):
            p = BackupSchedule(mode=mode)
            self.assertIsNone(p.next_after(datetime.now(timezone.utc)))
            self.assertIsNone(p.slot_at(datetime.now(timezone.utc)))

    def test_dst_skipped_and_duplicated_times(self):
        plan = BackupSchedule(mode='calendar', timezone='America/New_York', weekdays=[7], start='02:30')
        sunday = datetime.fromisoformat('2026-03-08T05:00:00+00:00')
        self.assertEqual(plan.next_after(sunday).isoformat(), '2026-03-15T02:30:00-04:00')
        self.assertEqual(plan.previous_at_or_before(sunday).isoformat(), '2026-03-01T02:30:00-05:00')
        plan = BackupSchedule(mode='calendar', timezone='America/New_York', weekdays=[7],
                              start='01:30', repeat_minutes=15, end='02:00')
        first = datetime.fromisoformat('2026-11-01T05:30:00+00:00')
        repeated = datetime.fromisoformat('2026-11-01T06:30:00+00:00')
        self.assertIsNotNone(plan.slot_at(first))
        self.assertIsNone(plan.slot_at(repeated))
        self.assertEqual(plan.next_after(repeated).isoformat(), '2026-11-01T02:00:00-05:00')
        self.assertEqual(plan.previous_at_or_before(repeated).isoformat(), '2026-11-01T01:45:00-04:00')

    def test_retry_completes_missing_index_without_recapturing_database(self):
        import asyncio
        from dataclasses import replace
        from pathlib import Path
        import tempfile
        from unittest.mock import Mock, patch

        from app.config import settings
        from app.database import Database
        from app.services.tasks import TaskManager

        instant = datetime.now(timezone.utc).replace(second=10, microsecond=0)
        plan = BackupSchedule(mode='calendar', timezone='UTC', start=instant.strftime('%H:%M'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = Database(root/'app.db')
            database.initialize()
            database.set_setting('backup_schedule', plan.model_dump())
            cfg = replace(settings, data_dir=root, database_path=database.path, upload_root=root/'uploads',
                          multimodal_enabled=True, notification_webhook_url='')
            task = TaskManager(database, cfg, Mock(), Mock())
            task.recovery = Mock()
            task.recovery.list.return_value = []
            task.recovery.create.side_effect = [OSError('index unavailable'), {'name':'recovered.tar'}]
            with patch('app.services.tasks.datetime') as clock:
                clock.now.return_value = instant
                with self.assertRaises(OSError):
                    asyncio.run(task._run_automatic_backup(plan))
                initial = task.backup_schedule_status()['last_run']
                self.assertEqual(set(initial), {'database'})
                asyncio.run(task._run_automatic_backup(plan))
                final = task.backup_schedule_status()['last_run']
                self.assertEqual(final['database'], initial['database'])
                self.assertEqual(final['recovery']['name'], 'recovered.tar')
                self.assertEqual(len(list((root/'backups').glob('*.db'))), 1)
                asyncio.run(task._run_automatic_backup(plan))
                self.assertEqual(task.recovery.create.call_count, 2)

    def test_idle_weekly_plan_waits_without_minute_database_reads(self):
        import asyncio
        from unittest.mock import AsyncMock, Mock, patch
        from app.services.tasks import TaskManager
        instant = datetime.fromisoformat('2026-12-04T09:10:00+00:00')
        plan = BackupSchedule(mode='calendar', timezone='UTC', weekdays=[1], start='12:00')
        manager = Mock()
        manager.stopping = False
        manager.backup_schedule.return_value = plan
        manager.backup_changed = asyncio.Event()
        manager._run_automatic_backup = AsyncMock()
        waits = []
        async def observe_wait(coroutine, timeout):
            coroutine.close()
            waits.append(timeout)
            raise asyncio.CancelledError
        with patch('app.services.tasks.datetime') as clock, patch('app.services.tasks.asyncio.wait_for', observe_wait):
            clock.now.return_value = instant
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(TaskManager._backup_loop(manager))
        self.assertEqual(waits, [3600])
