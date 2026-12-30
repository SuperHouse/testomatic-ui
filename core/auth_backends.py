# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 SuperHouse Automation Pty Ltd <info@superhouse.tv>
"""Authenticates an operator against Register (issue #4), caching a locally-hashed password so
the device keeps working if Register becomes unreachable - Testomatic testers are sometimes used
somewhere with intermittent connectivity. Register is authoritative whenever it's reachable: an
explicit rejection (wrong password, or not staff) is never overridden by a locally cached
credential. Only a genuine failure to reach Register at all - not a rejection - falls back to
the local check. An error in Register itself (5xx) counts as unreachable too, since Register did not
check the operator (RegisterAPIError.register_unavailable; see register_client)."""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import OperatorProfile
from .register_client import RegisterAPIError, verify_operator

User = get_user_model()

KEY_REFUSED_MESSAGE = (
    "Register refused this tester's API key, so your login could not be checked. Your email and password "
    "may be correct. Ask an administrator to check the tester's API key and that Register allows its IP address."
)
REGISTER_ERROR_MESSAGE = (
    'Register had an error (HTTP {status_code}), so it could not check your login. Until this is fixed, you can '
    'log in only if you have logged in on this tester before, with the password that you used then.'
)
UNREACHABLE_MESSAGE = (
    'This tester could not reach Register. Until it can, you can log in only if you have logged in on this '
    'tester before, with the password that you used then.'
)


class RegisterAuthBackend(ModelBackend):
    """get_user() and permission checks are inherited from ModelBackend unchanged - only
    authenticate() differs, since credentials are checked against Register first rather than
    only ever against a local password hash."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None

        try:
            profile_data = verify_operator(username, password)
        except RegisterAPIError as exc:
            self._set_login_error(request, exc)
            if exc.register_unavailable:
                return self._authenticate_locally(username, password)
            return None  # Register did not accept the login - no local fallback.

        return self._sync_local_user(username, profile_data, password)

    @staticmethod
    def _set_login_error(request, exc):
        """Sets request.register_login_error, which the login page shows in place of "didn't
        match" when the failure is not the operator's fault. The page shows it only if the login
        fails, so it does no harm when a local account is then accepted."""
        if request is None:
            return
        if exc.device_key_refused:
            request.register_login_error = KEY_REFUSED_MESSAGE
        elif exc.status_code is None:
            request.register_login_error = UNREACHABLE_MESSAGE
        elif exc.status_code not in (401, 403):
            request.register_login_error = REGISTER_ERROR_MESSAGE.format(status_code=exc.status_code)

    def _sync_local_user(self, email, profile_data, password):
        """Creates or updates the local account to match Register - including refreshing the
        cached password hash, so the local fallback below stays correct after a password change
        in Register, per issue #4's "update opportunistically on the next successful auth"."""
        user, _ = User.objects.get_or_create(username=email)
        user.email = email
        # first_name (last_name left blank) so the existing {{ user.get_full_name }} display in
        # partial-topnav.html picks this up with no template change needed.
        user.first_name = profile_data.get('full_name') or ''
        user.is_staff = True  # verify_operator() already refused a non-staff user
        # Only when the password has changed: set_password() makes a new hash (a new salt) even
        # for the same password, and Django's session auth hash comes from the password hash, so
        # every other login of this operator (another browser) was logged out at its next request
        # (found on OpenTorch 2026-12-28; fixed the same way in register-satellite 0.1.1).
        if not user.check_password(password):
            user.set_password(password)
        user.save()

        OperatorProfile.objects.update_or_create(
            user=user,
            defaults={
                'register_user_id': profile_data['id'],
                'full_name': profile_data.get('full_name') or '',
                'avatar_type': profile_data.get('avatar_type') or '',
            },
        )
        return user

    def _authenticate_locally(self, email, password):
        try:
            user = User.objects.get(username=email)
        except User.DoesNotExist:
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None


class LocalAccountBackend(ModelBackend):
    """Django's own password login, but only for accounts that did not come from Register (made
    with createsuperuser). Django tries the next backend when one returns None, and a Register
    operator has a cached password hash here. With the plain ModelBackend, that hash let an
    operator log in after RegisterAuthBackend had just rejected them."""

    def user_can_authenticate(self, user):
        return super().user_can_authenticate(user) and not OperatorProfile.objects.filter(user=user).exists()
