# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
"""The fitted Test Module and its IOMOD VDD values (testomatic-ui#22)."""
import sys
import types
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from testomatic.runner import RunReport

from core.models import DeviceSettings
from core.register_client import RegisterAPIError

from . import views
from .models import Design, TestModule, TestRun, TestSuite
from .sync import refresh_test_module, sync_test_modules, sync_test_suites
from .tests import MediaIsolatedTestCase, package_zip_bytes


def module_data(module_id=3, name='AQS fixture', version='2', notes='', iomods=None, iomod_types=None):
    return {
        'id': module_id,
        'notes': notes,
        'module_type': {'id': 2, 'name': name, 'version': version, 'iomods': iomods or [],
                        'iomod_types': iomod_types or []},
    }


def fake_testomatic_io():
    """testomatic_io imports only on a Raspberry Pi, so a run test puts a stand-in module in
    sys.modules for the import inside _run_test_suite()."""
    module = types.ModuleType('testomatic_io')
    module.Chassis = MagicMock
    module.TestModule = MagicMock
    return module


class TestModuleModelTest(TestCase):
    def test_label_and_vdd_display(self):
        module = TestModule(register_id=3, module_type_name='AQS fixture', module_type_version='2',
                            notes='Bench 2', iomod_vdd={'F': 3.3, 'B': 5.0})

        self.assertEqual(str(module), '#3 AQS fixture v2 (Bench 2)')
        self.assertEqual(module.iomod_vdd_display(), 'B: 5 V, F: 3.3 V')

    def test_vdd_display_is_empty_when_none_set(self):
        self.assertEqual(TestModule(register_id=3, module_type_name='X').iomod_vdd_display(), '')


    def test_types_display(self):
        module = TestModule(register_id=3, module_type_name='X',
                            iomod_types={'C': 'SERIAL_WOMBAT_8B', 'B': 'AD5593R', 'D': 'NEW'})

        self.assertEqual(module.iomod_types_display(), 'B: AD5593R, C: Serial Wombat 8B, D: NEW')


class SyncTestModulesTest(TestCase):
    @patch('test_suites.sync.list_test_modules')
    def test_sync_stores_the_iomod_types_apart_from_the_vdd(self, mock_list):
        mock_list.return_value = [module_data(
            iomods=[{'position': 'B', 'vdd': 5.0}],
            iomod_types=[{'position': 'B', 'type': 'AD5593R'}, {'position': 'C', 'type': 'MCP23008'}],
        )]

        sync_test_modules()

        module = TestModule.objects.get()
        self.assertEqual(module.iomod_vdd, {'B': 5.0})
        self.assertEqual(module.iomod_types, {'B': 'AD5593R', 'C': 'MCP23008'})

    @patch('test_suites.sync.list_test_modules')
    def test_sync_works_with_a_register_that_sends_no_types(self, mock_list):
        data = module_data()
        del data['module_type']['iomod_types']
        mock_list.return_value = [data]

        sync_test_modules()

        self.assertEqual(TestModule.objects.get().iomod_types, {})

    @patch('test_suites.sync.list_test_modules')
    def test_sync_creates_and_updates_modules(self, mock_list):
        mock_list.return_value = [module_data(iomods=[{'position': 'B', 'vdd': 5.0}])]
        self.assertEqual(sync_test_modules(), 1)

        mock_list.return_value = [module_data(notes='Bench 2', iomods=[{'position': 'B', 'vdd': 3.3}])]
        sync_test_modules()

        module = TestModule.objects.get()
        self.assertEqual(module.register_id, 3)
        self.assertEqual(module.module_type_name, 'AQS fixture')
        self.assertEqual(module.module_type_version, '2')
        self.assertEqual(module.notes, 'Bench 2')
        self.assertEqual(module.iomod_vdd, {'B': 3.3})

    @patch('test_suites.sync.list_test_modules', return_value=[])
    def test_sync_keeps_a_module_that_register_no_longer_lists(self, mock_list):
        TestModule.objects.create(register_id=9, module_type_name='Old')

        sync_test_modules()

        self.assertTrue(TestModule.objects.filter(register_id=9).exists())

    @patch('test_suites.sync.fetch_test_module')
    def test_refresh_updates_one_module(self, mock_fetch):
        module = TestModule.objects.create(register_id=3, module_type_name='AQS fixture', iomod_vdd={'B': 5.0})
        mock_fetch.return_value = module_data(iomods=[{'position': 'C', 'vdd': 5.0}])

        refresh_test_module(module)

        mock_fetch.assert_called_once_with(3)
        module.refresh_from_db()
        self.assertEqual(module.iomod_vdd, {'C': 5.0})

    @patch('test_suites.sync.list_test_modules', side_effect=RegisterAPIError('Not Found', status_code=404))
    @patch('test_suites.sync.list_test_suites', return_value=[])
    @patch('test_suites.sync.list_designs', return_value=[])
    def test_test_suite_sync_continues_when_the_module_list_fails(self, *mocks):
        with self.assertLogs('test_suites.sync', level='WARNING'):
            sync_test_suites()

    @patch('test_suites.sync.list_test_modules', return_value=[module_data()])
    @patch('test_suites.sync.list_test_suites', return_value=[])
    @patch('test_suites.sync.list_designs', return_value=[])
    def test_test_suite_sync_refreshes_the_module_list(self, *mocks):
        sync_test_suites()

        self.assertTrue(TestModule.objects.filter(register_id=3).exists())


class FittedTestModuleSettingsTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='op', password='secret123', is_staff=True)
        self.client.force_login(self.user)
        self.module = TestModule.objects.create(register_id=3, module_type_name='AQS fixture', iomod_vdd={'B': 5.0})
        self.other = TestModule.objects.create(register_id=4, module_type_name='Bare fixture')

    def test_settings_page_lists_the_stored_modules(self):
        response = self.client.get(reverse('device_settings_edit'))

        self.assertContains(response, '#3 AQS fixture')
        self.assertContains(response, '#4 Bare fixture')
        self.assertContains(response, '2 Test Modules stored')

    def test_settings_page_shows_the_iomod_types(self):
        self.module.iomod_types = {'B': 'AD5593R'}
        self.module.save()
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        self.assertContains(self.client.get(reverse('device_settings_edit')), 'IOMOD types: B: AD5593R.')

    @patch('core.views.refresh_test_module')
    def test_select_and_change_the_fitted_module(self, mock_refresh):
        self.client.post(reverse('fitted_test_module_save'), {'fitted_test_module': self.module.pk})
        self.assertEqual(DeviceSettings.get_solo().fitted_test_module, self.module)
        mock_refresh.assert_called_once_with(self.module)

        self.client.post(reverse('fitted_test_module_save'), {'fitted_test_module': self.other.pk})
        self.assertEqual(DeviceSettings.get_solo().fitted_test_module, self.other)

    @patch('core.views.refresh_test_module')
    def test_clear_the_fitted_module(self, mock_refresh):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        self.client.post(reverse('fitted_test_module_save'), {'fitted_test_module': ''})

        self.assertIsNone(DeviceSettings.get_solo().fitted_test_module)
        mock_refresh.assert_not_called()

    @patch('core.views.refresh_test_module', side_effect=RegisterAPIError('Could not reach Register'))
    def test_selection_is_saved_when_register_is_not_available(self, mock_refresh):
        response = self.client.post(
            reverse('fitted_test_module_save'), {'fitted_test_module': self.module.pk}, follow=True
        )

        self.assertEqual(DeviceSettings.get_solo().fitted_test_module, self.module)
        self.assertContains(response, 'could not be refreshed from Register')

    def test_unknown_module_changes_nothing(self):
        self.client.post(reverse('fitted_test_module_save'), {'fitted_test_module': 999})

        self.assertIsNone(DeviceSettings.get_solo().fitted_test_module)

    @patch('core.views.sync_test_modules', return_value=2)
    def test_update_list_from_register(self, mock_sync):
        response = self.client.post(reverse('test_module_list_refresh'), follow=True)

        mock_sync.assert_called_once()
        self.assertContains(response, 'Test Module list updated from Register (2 modules)')

    @patch('core.views.sync_test_modules', side_effect=RegisterAPIError('Could not reach Register'))
    def test_update_list_reports_a_register_error(self, mock_sync):
        response = self.client.post(reverse('test_module_list_refresh'), follow=True)

        self.assertContains(response, 'Could not get the Test Modules from Register')

    def test_saving_the_other_settings_keeps_the_fitted_module(self):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        self.client.post(reverse('device_settings_edit'), {
            'avrdude_path': '', 'openocd_path': '', 'stm32cubeprogrammer_path': '',
            'printer_name': 'Printer_POS-80', 'device_details_url_stem': '', 'timezone': 'Australia/Melbourne',
        })

        device_settings = DeviceSettings.get_solo()
        self.assertEqual(device_settings.printer_name, 'Printer_POS-80')
        self.assertEqual(device_settings.fitted_test_module, self.module)

    def test_views_are_post_only(self):
        self.assertEqual(self.client.get(reverse('fitted_test_module_save')).status_code, 405)
        self.assertEqual(self.client.get(reverse('test_module_list_refresh')).status_code, 405)


class FittedTestModuleRunTest(MediaIsolatedTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='op', password='secret123')
        self.client.force_login(self.user)
        design = Design.objects.create(register_id=133, sku='ABC123', name='Widget', hw_version='1.0')
        self.test_suite = TestSuite.objects.create(
            register_id=6, design=design, version=2, status='SAVED', register_created_dt='2026-08-26T10:02:56Z'
        )
        self.test_suite.package_file.save('6.zip', ContentFile(package_zip_bytes()), save=True)
        self.module = TestModule.objects.create(
            register_id=3, module_type_name='AQS fixture', module_type_version='2', iomod_vdd={'B': 5.0, 'F': 3.3},
            iomod_types={'B': 'AD5593R'},
        )

    def _run(self):
        """Runs _run_test_suite() with stand-in hardware and a mock TestRunner, and returns the
        RunResult and the iomod_vdd that TestRunner was given."""
        with patch.dict(sys.modules, {'testomatic_io': fake_testomatic_io()}), \
                patch('testomatic.runner.TestRunner') as mock_runner:
            mock_runner.return_value.run.return_value = RunReport()
            run_result = views._run_test_suite(self.test_suite)
        return run_result, mock_runner.call_args.kwargs['iomod_vdd']

    def test_run_gives_the_fitted_module_vdd_to_the_runner(self):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        run_result, iomod_vdd = self._run()

        self.assertIsNone(run_result.error)
        self.assertEqual(iomod_vdd, {'B': 5.0, 'F': 3.3})
        self.assertEqual(run_result.test_module, self.module)

    def test_run_gives_the_expected_iomod_types_to_the_runner(self):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        with patch.dict(sys.modules, {'testomatic_io': fake_testomatic_io()}), \
                patch('testomatic.runner.TestRunner', autospec=True) as mock_runner:
            mock_runner.return_value.run.return_value = RunReport()
            views._run_test_suite(self.test_suite)

        self.assertEqual(mock_runner.call_args.kwargs['iomod_types'], {'B': 'AD5593R'})

    def test_run_shows_and_records_a_wrong_iomod_type(self):
        """The real TestRunner, with a chassis that finds an MCP23008 in slot B."""
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})
        hardware = fake_testomatic_io()
        chassis = MagicMock()
        chassis.iomod.detect_type.return_value = 'MCP23008'
        hardware.Chassis = lambda: chassis

        with patch.dict(sys.modules, {'testomatic_io': hardware}):
            run_result = views._run_test_suite(self.test_suite)
        test_run = views._save_test_run(self.test_suite, '12345', self.user, run_result, timezone.now())

        warning = 'IOMOD B: AD5593R expected, but MCP23008 is fitted'
        self.assertIn(f'WARNING: {warning}', run_result.output)
        report = TestRun.objects.get(pk=test_run.pk).report
        self.assertIn(warning, report['warnings'])
        self.assertEqual(report['iomod_types'], {'B': 'MCP23008'})

    def test_run_gives_no_values_when_no_module_is_selected(self):
        run_result, iomod_vdd = self._run()

        self.assertIsNone(iomod_vdd)
        self.assertIsNone(run_result.test_module)

    def test_run_gives_no_values_when_the_module_has_none_set(self):
        self.module.iomod_vdd = {}
        self.module.save()
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        _run_result, iomod_vdd = self._run()

        self.assertIsNone(iomod_vdd)

    @patch('core.register_client.requests.get', side_effect=AssertionError('a run must not call Register'))
    def test_run_works_when_register_is_not_available(self, mock_get):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        run_result, iomod_vdd = self._run()

        self.assertIsNone(run_result.error)
        self.assertEqual(iomod_vdd, {'B': 5.0, 'F': 3.3})
        mock_get.assert_not_called()

    def test_run_page_shows_the_fitted_module(self):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})

        response = self.client.get(reverse('test_suites:detail', args=[self.test_suite.pk]))

        self.assertContains(response, '#3 AQS fixture v2')
        self.assertContains(response, 'B: 5 V, F: 3.3 V, other positions 3.3 V')
        self.assertContains(response, 'IOMOD types: B: AD5593R.')

    def test_run_page_warns_when_no_module_is_selected(self):
        response = self.client.get(reverse('test_suites:detail', args=[self.test_suite.pk]))

        self.assertContains(response, 'No Test Module selected: IOMOD VDD 3.3 V assumed')

    def test_test_run_records_the_module_and_vdd(self):
        DeviceSettings.objects.update_or_create(pk=1, defaults={'fitted_test_module': self.module})
        run_result = views.RunResult(
            'output', True, None, RunReport(iomod_vdd={'B': 5.0}, warnings=['IOMOD F: no module']), [], self.module
        )

        test_run = views._save_test_run(self.test_suite, '12345', self.user, run_result, timezone.now())

        report = TestRun.objects.get(pk=test_run.pk).report
        self.assertEqual(report['iomod_vdd'], {'B': 5.0})
        self.assertEqual(report['warnings'], ['IOMOD F: no module'])
        self.assertEqual(report['test_module']['register_id'], 3)
        self.assertEqual(report['test_module']['iomod_vdd'], {'B': 5.0, 'F': 3.3})
        self.assertEqual(report['test_module']['iomod_types'], {'B': 'AD5593R'})

