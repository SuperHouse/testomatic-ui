# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from test_suites.models import TestModule
from test_suites.sync import refresh_test_module, sync_test_modules

from .forms import DeviceSettingsForm, FittedTestModuleForm
from .models import DeviceSettings
from .register_client import RegisterAPIError


@login_required
def home(request):
    return render(request, 'core/home.html')


@staff_member_required
def device_settings_edit(request):
    """Edits this device's own DeviceSettings singleton: the firmware-upload tool paths
    test_suites.views._run_test_suite() reads when it constructs a TestRunner, plus the test
    docket printer name (issue #7). See DeviceSettings' own docstring for why this is
    device-side config, separate from a Test Suite's own (Register-defined) config."""
    device_settings = DeviceSettings.get_solo()

    if request.method == 'POST':
        form = DeviceSettingsForm(request.POST, instance=device_settings)
        if form.is_valid():
            form.save()
            messages.success(request, 'Tester settings saved.')
            return redirect('device_settings_edit')
    else:
        form = DeviceSettingsForm(instance=device_settings)

    return render(request, 'core/device_settings_edit.html', {
        'form': form,
        'fitted_form': FittedTestModuleForm(initial={'fitted_test_module': device_settings.fitted_test_module}),
        'fitted_test_module': device_settings.fitted_test_module,
        'test_module_count': TestModule.objects.count(),
    })


@staff_member_required
@require_POST
def fitted_test_module_save(request):
    """Saves the fitted Test Module (testomatic-ui#22), then gets that module again from
    Register so that its IOMOD VDD values are current. If Register cannot give it, the
    selection is still saved and the stored copy is used."""
    form = FittedTestModuleForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Select a Test Module from the list.')
        return redirect('device_settings_edit')

    device_settings = DeviceSettings.get_solo()
    test_module = form.cleaned_data['fitted_test_module']
    device_settings.fitted_test_module = test_module
    device_settings.save(update_fields=['fitted_test_module'])

    if test_module is None:
        messages.success(request, 'No Test Module selected. Every IOMOD uses 3.3 V.')
        return redirect('device_settings_edit')

    try:
        refresh_test_module(test_module)
    except RegisterAPIError as exc:
        messages.warning(
            request,
            f'Fitted Test Module saved, but it could not be refreshed from Register ({exc.message}). '
            'The stored IOMOD VDD values are used.',
        )
    else:
        messages.success(request, f'Fitted Test Module saved: {test_module}.')
    return redirect('device_settings_edit')


@staff_member_required
@require_POST
def test_module_list_refresh(request):
    """Gets the list of Test Modules again from Register (testomatic-ui#22)."""
    try:
        count = sync_test_modules()
    except RegisterAPIError as exc:
        messages.error(request, f'Could not get the Test Modules from Register: {exc.message}')
    else:
        messages.success(request, f'Test Module list updated from Register ({count} modules).')
    return redirect('device_settings_edit')
