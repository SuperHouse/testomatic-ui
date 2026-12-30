# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
"""Client for the Register API endpoints this project consumes (Register's API.md): the Test
Suite Package endpoints (staff-only on Register's side), the Design list endpoint, the Design
Asset endpoints, the Test Module endpoints, and the operator-credential-verification endpoint. Requires REGISTER_API_URL /
REGISTER_API_KEY to be configured (see .env.template)."""
import requests
from django.conf import settings

REQUEST_TIMEOUT_SECONDS = 10


class RegisterAPIError(Exception):
    """Raised for any failure talking to Register: unconfigured settings, a network error, or a
    non-2xx response. status_code is None for the first two cases. device_key_refused is True when
    Register refused this device's own API key, as opposed to an operator's credentials."""

    def __init__(self, message, status_code=None, device_key_refused=False):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.device_key_refused = device_key_refused

    @property
    def register_unavailable(self):
        """True when Register did not check anything: it could not be reached, or it had an error
        of its own (5xx). Only then may a login use the locally cached password."""
        return self.status_code is None or self.status_code >= 500


def _require_config():
    if not settings.REGISTER_API_URL or not settings.REGISTER_API_KEY:
        raise RegisterAPIError('REGISTER_API_URL and REGISTER_API_KEY must both be configured')


def _handle_response(response):
    if response.status_code != 200:
        message = response.text
        has_message = False
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict) and 'message' in data:
            message = data['message']
            has_message = True
        # A 401 from an endpoint itself (auth/verify/: wrong email or password) has a 'message'.
        # Without one, it is from the API key check that comes before the endpoint.
        device_key_refused = response.status_code == 401 and not has_message
        if device_key_refused:
            message = "Register refused this tester's API key"
        raise RegisterAPIError(message, status_code=response.status_code, device_key_refused=device_key_refused)

    return response


def _get(path, params=None):
    _require_config()

    url = f'{settings.REGISTER_API_URL}/api/v1/{path}'
    headers = {'X-API-Key': settings.REGISTER_API_KEY}

    try:
        response = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RegisterAPIError(f'Could not reach Register: {exc}') from exc

    return _handle_response(response)


def _post(path, json=None):
    _require_config()

    url = f'{settings.REGISTER_API_URL}/api/v1/{path}'
    headers = {'X-API-Key': settings.REGISTER_API_KEY}

    try:
        response = requests.post(url, headers=headers, json=json, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RegisterAPIError(f'Could not reach Register: {exc}') from exc

    return _handle_response(response)


def list_test_suites(design_id=None):
    """Returns every finalised (SAVED) Test Suite Package, or just those for one design when
    design_id is given, as a list of dicts (id, design_id, version, status, created_dt)."""
    params = {'design_id': design_id} if design_id is not None else None
    return _get('test-suites/', params=params).json()


def fetch_test_suite(suite_id):
    """Downloads one Test Suite Package by its id (as returned by list_test_suites), returning
    the raw ZIP archive bytes (containing test-suite-definition.json)."""
    return _get(f'test-suites/{suite_id}/download/').content


def list_designs(client_pk=None):
    """Returns every Design visible to this API key (every design, for a staff key), or just
    those for one client when client_pk is given, as a list of dicts (id, sku, client, name,
    hw_version, description)."""
    params = {'client_pk': client_pk} if client_pk is not None else None
    return _get('designs/', params=params).json()


def list_design_assets(design_id=None, asset_type=None):
    """Returns Design Assets (e.g. a Design's PCB_TOP/PCB_BOTTOM images), optionally filtered by
    design and/or asset type, as a list of dicts (id, design_id, asset_type, name,
    uploaded_dt)."""
    params = {}
    if design_id is not None:
        params['design_id'] = design_id
    if asset_type is not None:
        params['asset_type'] = asset_type
    return _get('design-assets/', params=params or None).json()


def fetch_design_asset(asset_id):
    """Downloads one Design Asset's file by its id (as returned by list_design_assets).
    Returns (raw file bytes, content-type) - unlike fetch_test_suite, the content-type isn't
    fixed (a Design Asset can be a PNG, JPEG, etc.), so the caller needs it to pick a correct
    file extension when saving."""
    response = _get(f'design-assets/{asset_id}/download/')
    return response.content, response.headers.get('Content-Type')


def list_test_modules():
    """Returns every physical Test Module in Register (testomatic-ui#22), as a list of dicts
    (id, notes, module_type{id, name, version, iomods[{position, vdd}],
    iomod_types[{position, type}]}). Accepts a staff key or a Tester key on Register's side.
    `iomods` lists only the positions that have a VDD set, and `iomod_types` only those that have
    a type set."""
    return _get('test-modules/').json()


def fetch_test_module(module_id):
    """Returns one Test Module by its Register id, in the same shape as list_test_modules()
    (register#174)."""
    return _get(f'test-modules/{module_id}/').json()


def verify_operator(email, password):
    """Checks an operator's Register credentials via POST /api/v1/auth/verify/, authenticated
    as this device (X-API-Key) rather than as the operator. Returns the operator's profile dict
    (id, email, full_name, avatar_type, is_staff) on success.

    Raises RegisterAPIError on any failure - callers care about the distinction between
    RegisterAPIError.status_code being None (Register couldn't be reached at all: a network
    failure, DNS failure, timeout, or unconfigured settings) versus a real HTTP status (401
    invalid credentials, 403 not staff - Register was reached and explicitly rejected these
    credentials). See core.auth_backends.RegisterAuthBackend, which only falls back to a
    locally cached credential in the unreachable case, never on an explicit rejection."""
    return _post('auth/verify/', json={'email': email, 'password': password}).json()
