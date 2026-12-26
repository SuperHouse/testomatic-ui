# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
from django.urls import path

from core import views

urlpatterns = [
    path('', views.home, name='home'),
    path('settings/', views.device_settings_edit, name='device_settings_edit'),
    path('settings/fitted-test-module/', views.fitted_test_module_save, name='fitted_test_module_save'),
    path('settings/test-modules/refresh/', views.test_module_list_refresh, name='test_module_list_refresh'),
]
