# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
from pathlib import Path

from django.conf import settings
from django.db import models


def design_thumbnail_upload_path(instance, filename):
    return f'design_thumbnails/{instance.register_id}{Path(filename).suffix}'


class Design(models.Model):
    """Local cache of a Register Design (device/models.py Design), refreshed via
    core.register_client.list_designs(). thumbnail is null until fetch_design_thumbnail() (see
    test_suites.sync) finds a PCB_TOP Design Asset for it over Register's issue #117 API - a
    design with no PCB_TOP asset (or fetched before #117 existed) stays null, and the UI falls
    back to a generic icon."""
    register_id = models.PositiveIntegerField(unique=True)
    sku = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    client_name = models.CharField(max_length=255, blank=True)
    hw_version = models.CharField(max_length=50, blank=True)
    description = models.TextField(blank=True)
    thumbnail = models.FileField(upload_to=design_thumbnail_upload_path, null=True, blank=True)
    synced_dt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sku', 'name']

    def __str__(self):
        return f'{self.sku} {self.name}'.strip()


class TestModule(models.Model):
    """Local cache of a Register Test Module (testing/models.py TestModule) and the IOMOD VDD
    values of its type (testomatic-ui#22, register#174). The operator selects the fitted one as
    core.models.DeviceSettings.fitted_test_module, and test_suites.views._run_test_suite() gives
    its iomod_vdd to TestRunner. A run reads only this copy, so it works when Register cannot be
    reached. Refreshed by test_suites.sync: the whole list with every Test Suite refresh, and the
    selected module again when the operator selects it.

    iomod_vdd maps an IOMOD position to its VDD in volts, e.g. {"B": 5.0}. A position that is
    not there has no value in Register, and the driver uses its safe default (3.3V).

    iomod_types maps an IOMOD position to the type of IOMOD that it needs, e.g.
    {"B": "AD5593R"}. The operator sees it, and TestRunner compares it with the fitted IOMODs at
    the start of a run and warns about a difference."""
    __test__ = False  # not a test class, despite the Test* name

    # Labels for Register's TestModuleTypeIOMOD.IOMOD_TYPE_CHOICES where the value is not the
    # label. An unknown type shows as its value.
    IOMOD_TYPE_LABELS = {'SERIAL_WOMBAT_8B': 'Serial Wombat 8B'}

    register_id = models.PositiveIntegerField(unique=True)
    notes = models.TextField(blank=True)
    module_type_name = models.CharField(max_length=255)
    module_type_version = models.CharField(max_length=100, blank=True)
    iomod_vdd = models.JSONField(default=dict, blank=True)
    iomod_types = models.JSONField(default=dict, blank=True)
    synced_dt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['register_id']

    def __str__(self):
        label = f'#{self.register_id} {self.module_type_name}'
        if self.module_type_version:
            label += f' v{self.module_type_version}'
        if self.notes:
            label += f' ({self.notes})'
        return label

    def iomod_vdd_display(self):
        """The set positions as text, e.g. "B: 5 V, F: 3.3 V". Empty when none are set."""
        return ', '.join(f'{position}: {vdd:g} V' for position, vdd in sorted(self.iomod_vdd.items()))

    def iomod_types_display(self):
        """The slots with a type as text, e.g. "B: AD5593R, C: MCP23008". Empty when none are set."""
        return ', '.join(f'{position}: {self.IOMOD_TYPE_LABELS.get(iomod_type, iomod_type)}'
                         for position, iomod_type in sorted(self.iomod_types.items()))


def test_suite_package_upload_path(instance, filename):
    return f'test_suite_packages/{instance.design.sku}/{instance.register_id}.zip'


class TestSuite(models.Model):
    """Local cache of one Register Test Suite Package (testing/models.py TestSuite), keyed on
    Register's own primary key. Register never mutates a finalised (SAVED) suite, so syncing is
    insert-only - see test_suites.sync. package_file is null until the ZIP has been downloaded;
    sync.py only auto-fetches the latest version per design, so an older version's package_file
    stays null unless fetched manually."""
    SAVED = 'SAVED'
    DRAFT = 'DRAFT'
    STATUS_CHOICES = [(SAVED, 'Saved'), (DRAFT, 'Draft')]

    register_id = models.PositiveIntegerField(unique=True)
    design = models.ForeignKey(Design, related_name='test_suites', on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    register_created_dt = models.DateTimeField()
    package_file = models.FileField(upload_to=test_suite_package_upload_path, null=True, blank=True)
    package_fetched_dt = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['design', '-version']

    def __str__(self):
        return f'{self.design} v{self.version}'

    def is_current_version(self):
        """Whether this is the highest version number synced for its design - compared against
        every synced version, not just fetched ones, since a newer version can exist in our
        metadata before its package has been downloaded."""
        return self.version == self.design.test_suites.aggregate(models.Max('version'))['version__max']


def docket_image_upload_path(instance, filename):
    return f'dockets/{instance.test_suite.design.sku}/{instance.pk}.png'


class TestRun(models.Model):
    """One execution of a TestSuite against a physical device (issues #6/#8). Created only when
    testomatic-runner actually returns a RunReport - not when the run couldn't even start (e.g.
    hardware support unavailable on this device), matching
    test_suites.views._run_test_suite()'s existing error-only-path behaviour for that case.

    report is the structured, per-step result (RunReport.outcomes plus report.aborted, and the
    suite's manual_checks) - the "detailed... structured... grouped by Test Step" storage issue #6
    asks for, ready for a future batch-upload transport to Register without re-running anything.

    docket_image is the actual bitmap sent to the printer - kept as the source of truth for
    reprints (see test_suites.views.test_run_reprint) so a historical docket's exact appearance
    survives future changes to docket.py's rendering.
    """
    test_suite = models.ForeignKey(TestSuite, related_name='test_runs', on_delete=models.PROTECT)
    serial_number = models.CharField(max_length=100)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    started_dt = models.DateTimeField()
    finished_dt = models.DateTimeField()
    passed = models.BooleanField()
    aborted = models.BooleanField(default=False)
    report = models.JSONField()
    docket_text = models.TextField(blank=True)
    docket_image = models.FileField(upload_to=docket_image_upload_path, null=True, blank=True)
    docket_printed_dt = models.DateTimeField(null=True, blank=True)
    docket_print_error = models.TextField(blank=True)

    class Meta:
        ordering = ['-finished_dt']

    def __str__(self):
        return f'{self.test_suite} — Serial {self.serial_number} ({self.finished_dt:%Y-%m-%d %H:%M})'
