# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
import io
import json
import zipfile

from django.http import Http404
from django.test import SimpleTestCase

from .test_suite_package import parse_test_suite_package, read_package_file


def _package_zip(test_steps=None, manual_checks=None, notes=None):
    data = {
        'export_schema_version': 1,
        'design': {'id': 133, 'sku': 'ABC123', 'name': 'Widget', 'hw_version': '1.0'},
        'test_suite': {'id': 6, 'version': 2, 'status': 'SAVED', 'notes': notes, 'created_dt': '2026-08-26T10:02:56Z'},
        'test_steps': test_steps or [],
        'manual_checks': manual_checks or [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('widget-hw1_0-test-suite-v2/test-suite-definition.json', json.dumps(data))
    buffer.seek(0)
    return buffer


class ParseTestSuitePackageTest(SimpleTestCase):
    def test_reads_notes(self):
        package = parse_test_suite_package(_package_zip(notes='Handle with care'))
        self.assertEqual(package.notes, 'Handle with care')

    def test_empty_steps_and_checks(self):
        package = parse_test_suite_package(_package_zip())
        self.assertEqual(package.steps, [])
        self.assertEqual(package.manual_checks, [])

    def test_manual_check_text_and_color(self):
        package = parse_test_suite_package(_package_zip(manual_checks=[{'order': 1, 'text': 'Check the case'}]))
        [check] = package.manual_checks
        self.assertEqual(check.text, 'Check the case')
        self.assertEqual(check.get_color(), '#6610f2')  # same as OPERATOR_INTERVENTION


class StepDisplayConfigSummaryTest(SimpleTestCase):
    def _step(self, step_type, config, abort_on_fail=False):
        package = parse_test_suite_package(_package_zip(test_steps=[
            {'order': 1, 'step_type': step_type, 'name': 'Step', 'abort_on_fail': abort_on_fail, 'config': config},
        ]))
        [step] = package.steps
        return step

    def test_delay(self):
        step = self._step('DELAY', {'delay_ms': 500})
        self.assertEqual(step.get_config_summary(), '500 ms')
        self.assertEqual(step.get_color(), '#6c757d')
        self.assertEqual(step.get_step_type_display(), 'Delay')

    def test_upload_firmware_avrdude(self):
        step = self._step(
            'UPLOAD_FIRMWARE_AVRDUDE',
            {'port': '/dev/ttyUSB0', 'mcu': 'atmega328p', 'firmware_file': 'main.hex'},
        )
        self.assertEqual(step.get_config_summary(), 'atmega328p via /dev/ttyUSB0 — main.hex')
        self.assertEqual(step.get_color(), '#0d6efd')
        self.assertEqual(step.get_step_type_display(), 'Upload Firmware (avrdude)')

    def test_upload_firmware_esptool_counts_images(self):
        step = self._step(
            'UPLOAD_FIRMWARE_ESPTOOL',
            {
                'port': '/dev/ttyUSB0', 'chip': 'esp32',
                'images': [{'address': '0x1000', 'file': 'boot.bin'}, {'address': '0x10000', 'file': 'app.bin'}],
            },
        )
        self.assertEqual(step.get_config_summary(), 'esp32 via /dev/ttyUSB0 — 2 image(s)')
        self.assertEqual(step.get_color(), '#0d6efd')

    def test_upload_firmware_openocd(self):
        step = self._step(
            'UPLOAD_FIRMWARE_OPENOCD',
            {
                'interface_config': 'interface/stlink.cfg', 'target_config': 'target/stm32f4x.cfg',
                'firmware_file': 'app.bin',
            },
        )
        self.assertEqual(step.get_config_summary(), 'target/stm32f4x.cfg via interface/stlink.cfg — app.bin')

    def test_upload_firmware_stm32cubeprogrammer(self):
        step = self._step(
            'UPLOAD_FIRMWARE_STM32CUBEPROGRAMMER',
            {'connection_interface': 'SWD', 'firmware_file': 'app.bin'},
        )
        self.assertEqual(step.get_config_summary(), 'SWD — app.bin')

    def test_beep_defaults_count_to_one(self):
        step = self._step('BEEP', {'duration_ms': 200})
        self.assertEqual(step.get_config_summary(), '1 × 200 ms')

    def test_beep_with_count(self):
        step = self._step('BEEP', {'duration_ms': 200, 'count': 3})
        self.assertEqual(step.get_config_summary(), '3 × 200 ms')

    def test_python_single_line(self):
        step = self._step('PYTHON', {'python_code': 'print("hello")'})
        self.assertEqual(step.get_config_summary(), 'print("hello")')

    def test_python_multi_line_shows_remaining_count(self):
        step = self._step('PYTHON', {'python_code': 'a = 1\nb = 2\nc = 3'})
        self.assertEqual(step.get_config_summary(), 'a = 1 (+2 more lines)')

    def test_read_sensed_voltage(self):
        step = self._step('READ_SENSED_VOLTAGE', {
            'iomod': 'B', 'pin': '3', 'r_upper_ohms': 20000, 'r_lower_ohms': 4700, 'min_v': 4.75, 'max_v': 5.25,
        })
        self.assertEqual(step.get_step_type_display(), 'Read Sensed Voltage')
        self.assertEqual(step.get_color(), '#146c43')
        self.assertEqual(step.get_config_summary(), 'IOMOD B Pin 3 via 20k/4.7k: 4.75–5.25 V')

    def test_iomod_analog_read_with_both_bounds(self):
        step = self._step('IOMOD_ANALOG_READ', {'iomod': 'A', 'pin': '3', 'expect_min': 10, 'expect_max': 20})
        self.assertEqual(step.get_config_summary(), 'IOMOD A Pin 3: expect 10–20')

    def test_iomod_analog_read_with_only_min_bound(self):
        step = self._step('IOMOD_ANALOG_READ', {'iomod': 'A', 'pin': '3', 'expect_min': 10})
        self.assertEqual(step.get_config_summary(), 'IOMOD A Pin 3: expect ≥10')

    def test_iomod_analog_read_with_no_bounds(self):
        step = self._step('IOMOD_ANALOG_READ', {'iomod': 'A', 'pin': '3'})
        self.assertEqual(step.get_config_summary(), 'IOMOD A Pin 3: expect any')

    def test_led_spectral_reading_without_mux(self):
        step = self._step('LED_SPECTRAL_READING', {'i2c_addr': '0x29', 'r_min': 1, 'r_max': 2})
        summary = step.get_config_summary()
        self.assertTrue(summary.startswith('I2C 0x29 —'))
        self.assertIn('R 1–2', summary)
        self.assertIn('G any', summary)

    def test_led_spectral_reading_with_mux(self):
        step = self._step('LED_SPECTRAL_READING', {'i2c_addr': '0x29', 'mux_addr': '0x70', 'mux_chan': 2})
        self.assertTrue(step.get_config_summary().startswith('MUX 0x70:2 I2C 0x29 —'))

    def test_operator_intervention_truncates_long_message(self):
        step = self._step('OPERATOR_INTERVENTION', {'message': 'x' * 100})
        summary = step.get_config_summary()
        self.assertEqual(len(summary), 80)
        self.assertTrue(summary.endswith('...'))

    def test_operator_intervention_empty_message(self):
        step = self._step('OPERATOR_INTERVENTION', {'message': ''})
        self.assertEqual(step.get_config_summary(), 'No message')

    def test_abort_on_fail_flag(self):
        step = self._step('DELAY', {'delay_ms': 1}, abort_on_fail=True)
        self.assertTrue(step.abort_on_fail)

    def test_unknown_step_type_falls_back_gracefully(self):
        step = self._step('SOME_FUTURE_TYPE', {'foo': 'bar'})
        self.assertEqual(step.get_color(), '#6c757d')
        self.assertEqual(step.get_step_type_display(), 'Some Future Type')
        self.assertIn('foo', step.get_config_summary())


class StepDisplayDiagnosticTest(SimpleTestCase):
    """register#127: a step's optional diagnostic note/images."""

    def test_defaults_to_empty_when_absent(self):
        package = parse_test_suite_package(_package_zip(test_steps=[
            {'order': 1, 'step_type': 'DELAY', 'name': 'Step', 'abort_on_fail': False, 'config': {'delay_ms': 1}},
        ]))
        [step] = package.steps
        self.assertEqual(step.diagnostic_note, '')
        self.assertEqual(step.diagnostic_images, [])

    def test_reads_note_and_images_when_present(self):
        package = parse_test_suite_package(_package_zip(test_steps=[
            {
                'order': 1, 'step_type': 'DELAY', 'name': 'Step', 'abort_on_fail': False, 'config': {'delay_ms': 1},
                'diagnostic': {'note': 'Check U3', 'images': ['diagnostics/1/u3.jpg']},
            },
        ]))
        [step] = package.steps
        self.assertEqual(step.diagnostic_note, 'Check U3')
        self.assertEqual(step.diagnostic_images, ['diagnostics/1/u3.jpg'])


class ReadPackageFileTest(SimpleTestCase):
    """register#127: reading a diagnostic image's bytes out of a Test Suite Package ZIP by its
    package-relative path."""

    def _package_with_file(self, path, content):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('widget-hw1_0-test-suite-v2/test-suite-definition.json', json.dumps({
                'export_schema_version': 1,
                'design': {'id': 133, 'sku': 'ABC123', 'name': 'Widget', 'hw_version': '1.0'},
                'test_suite': {'id': 6, 'version': 2, 'status': 'SAVED', 'notes': None, 'created_dt': '2026-08-26T10:02:56Z'},
                'test_steps': [], 'manual_checks': [],
            }))
            archive.writestr(f'widget-hw1_0-test-suite-v2/{path}', content)
        buffer.seek(0)
        return buffer

    def test_reads_bytes_and_guesses_content_type(self):
        package = self._package_with_file('diagnostics/12/u3.jpg', b'\xff\xd8\xff\xe0jpeg-bytes')
        content, content_type = read_package_file(package, 'diagnostics/12/u3.jpg')
        self.assertEqual(content, b'\xff\xd8\xff\xe0jpeg-bytes')
        self.assertEqual(content_type, 'image/jpeg')

    def test_raises_404_for_missing_path(self):
        package = self._package_with_file('diagnostics/12/u3.jpg', b'jpeg-bytes')
        with self.assertRaises(Http404):
            read_package_file(package, 'diagnostics/12/does-not-exist.jpg')
