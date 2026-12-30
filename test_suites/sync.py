# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
"""Refreshes the local Design/TestSuite/TestModule cache from Register. Shared by the sync_test_suites
management command (cron-able) and the "Update Now" view - one code path for both."""
import logging
import mimetypes

from django.core.files.base import ContentFile
from django.utils import timezone

from core.register_client import (
    RegisterAPIError,
    fetch_design_asset,
    fetch_test_module,
    fetch_test_suite,
    list_design_assets,
    list_designs,
    list_test_modules,
    list_test_suites,
)
from .models import Design, TestModule, TestSuite

logger = logging.getLogger(__name__)


def sync_test_suites():
    """Upserts Design/TestSuite metadata from Register (insert-only for TestSuite - Register
    never mutates a finalised suite), then ensures the latest version of every design's Test
    Suite has its package downloaded. Never deletes rows or files, and never re-fetches or
    touches an already-fetched package, including one that's no longer the latest version."""
    for data in list_designs():
        Design.objects.update_or_create(
            register_id=data['id'],
            defaults={
                'sku': data['sku'],
                'name': data['name'],
                'client_name': (data.get('client') or {}).get('company_name') or '',
                'hw_version': data['hw_version'] or '',
                'description': data['description'] or '',
            },
        )

    designs_by_register_id = {design.register_id: design for design in Design.objects.all()}

    for data in list_test_suites():
        design = designs_by_register_id.get(data['design_id'])
        if design is None:
            # Test Suite for a design our API key can't/didn't see via list_designs() - skip
            # rather than fail the whole sync over one inconsistent row.
            continue
        TestSuite.objects.get_or_create(
            register_id=data['id'],
            defaults={
                'design': design,
                'version': data['version'],
                'status': data['status'],
                'register_created_dt': data['created_dt'],
            },
        )

    for design in Design.objects.all():
        latest = design.test_suites.order_by('-version').first()
        if latest is None:
            # No Test Suite for this design, so it won't appear on the Test Suites list -
            # skip its thumbnail too, rather than fetching one for every design in Register.
            continue
        if not latest.package_file:
            fetch_test_suite_package(latest)
        if not design.thumbnail:
            fetch_design_thumbnail(design)

    # testomatic-ui#22: the issue asks for the Test Module copy to be refreshed with the Test
    # Suites. A failure here must not stop the Test Suite refresh, which has already been done,
    # e.g. a Register version without the test-modules/ endpoint.
    try:
        sync_test_modules()
    except RegisterAPIError as exc:
        logger.warning('Could not refresh the Test Modules from Register: %s', exc.message)


def _test_module_fields(data):
    module_type = data['module_type']
    return {
        'notes': data.get('notes') or '',
        'module_type_name': module_type['name'],
        'module_type_version': module_type.get('version') or '',
        'iomod_vdd': {iomod['position']: iomod['vdd'] for iomod in module_type.get('iomods', [])},
        # Not in the reply of an older Register version.
        'iomod_types': {iomod['position']: iomod['type'] for iomod in module_type.get('iomod_types', [])},
    }


def sync_test_modules():
    """Upserts every Test Module in Register into the local copy (testomatic-ui#22) and returns
    how many there are. Never deletes a row: a module that Register no longer lists stays, so
    the selection of the fitted module never disappears under the operator. Raises
    RegisterAPIError."""
    data = list_test_modules()
    for module in data:
        TestModule.objects.update_or_create(register_id=module['id'], defaults=_test_module_fields(module))
    return len(data)


def refresh_test_module(test_module):
    """Gets one Test Module again from Register and updates its local copy, e.g. when the
    operator selects it as the fitted module. Raises RegisterAPIError; the old copy stays."""
    for field, value in _test_module_fields(fetch_test_module(test_module.register_id)).items():
        setattr(test_module, field, value)
    test_module.save()


def fetch_test_suite_package(test_suite):
    """Fetches and stores one specific TestSuite's package, regardless of whether it's the
    latest version for its design. Used by sync_test_suites() above for the latest version of
    each design, and directly by the manual per-row Fetch action for older versions."""
    if test_suite.package_file:
        return

    content = fetch_test_suite(test_suite.register_id)
    test_suite.package_file.save(f'{test_suite.register_id}.zip', ContentFile(content), save=False)
    test_suite.package_fetched_dt = timezone.now()
    test_suite.save()


def fetch_design_thumbnail(design):
    """Fetches and stores a design's PCB_TOP Design Asset as its thumbnail (Register issue
    #117), if one exists. Leaves design.thumbnail null (the UI falls back to a generic icon)
    when the design has no PCB_TOP asset - not an error, just nothing to show."""
    if design.thumbnail:
        return

    assets = list_design_assets(design_id=design.register_id, asset_type='PCB_TOP')
    if not assets:
        return

    content, content_type = fetch_design_asset(assets[0]['id'])
    extension = mimetypes.guess_extension(content_type) if content_type else None
    design.thumbnail.save(f'{design.register_id}{extension or ".png"}', ContentFile(content), save=True)
