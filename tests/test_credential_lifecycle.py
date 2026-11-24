import asyncio
import unittest

from astrbot_plugin_bilibili.core.credential_lifecycle import (
    CredentialLifecycle,
    CredentialRefreshStatus,
)


class FakeCredential:
    def __init__(self, refresh_required=False, check_error=None, refresh_error=None):
        self.sessdata = "old_sessdata"
        self.bili_jct = "old_jct"
        self.dedeuserid = "100"
        self.ac_time_value = "old_refresh_token"
        self.refresh_required = refresh_required
        self.check_error = check_error
        self.refresh_error = refresh_error
        self.refresh_calls = 0

    async def check_refresh(self):
        if self.check_error:
            raise self.check_error
        return self.refresh_required

    async def refresh(self):
        self.refresh_calls += 1
        if self.refresh_error:
            raise self.refresh_error
        self.sessdata = "new_sessdata"
        self.bili_jct = "new_jct"
        self.ac_time_value = "new_refresh_token"
        self.refresh_required = False


class FakeClient:
    def __init__(self, credential):
        self.credential = credential
        self.proxy_applied = 0

    def _apply_proxy(self):
        self.proxy_applied += 1

    def get_credential_dict(self):
        credential = self.credential
        if credential is None:
            return None
        return {
            "sessdata": credential.sessdata,
            "bili_jct": credential.bili_jct,
            "buvid3": None,
            "buvid4": None,
            "dedeuserid": credential.dedeuserid,
            "ac_time_value": credential.ac_time_value,
        }

    def set_credential(self, credential_dict):
        credential = FakeCredential()
        credential.sessdata = credential_dict["sessdata"]
        credential.bili_jct = credential_dict["bili_jct"]
        credential.dedeuserid = credential_dict["dedeuserid"]
        credential.ac_time_value = credential_dict["ac_time_value"]
        self.credential = credential


class CredentialLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def _lifecycle(self, client, saved, managed=True):
        async def save(credential):
            saved.append(credential)

        return CredentialLifecycle(lambda: client, save, lambda: managed)

    async def test_skips_config_only_credential(self):
        client = FakeClient(FakeCredential(refresh_required=True))
        saved = []

        result = await self._lifecycle(client, saved, managed=False).refresh_if_required()

        self.assertEqual(result.status, CredentialRefreshStatus.NOT_MANAGED)
        self.assertEqual(client.credential.refresh_calls, 0)
        self.assertEqual(saved, [])

    async def test_refreshes_and_persists_when_server_requires_it(self):
        client = FakeClient(FakeCredential(refresh_required=True))
        saved = []

        result = await self._lifecycle(client, saved).refresh_if_required()

        self.assertEqual(result.status, CredentialRefreshStatus.REFRESHED)
        self.assertEqual(client.credential.refresh_calls, 1)
        self.assertEqual(saved[0]["sessdata"], "new_sessdata")
        self.assertEqual(client.proxy_applied, 1)

    async def test_requires_relogin_when_refresh_token_missing(self):
        credential = FakeCredential(refresh_required=True)
        credential.ac_time_value = ""
        client = FakeClient(credential)

        result = await self._lifecycle(client, []).refresh_if_required()

        self.assertEqual(result.status, CredentialRefreshStatus.RELOGIN_REQUIRED)
        self.assertEqual(credential.refresh_calls, 0)

    async def test_restores_old_credential_when_persist_fails(self):
        client = FakeClient(FakeCredential(refresh_required=True))

        async def fail_to_save(_credential):
            raise OSError("disk unavailable")

        lifecycle = CredentialLifecycle(lambda: client, fail_to_save, lambda: True)
        result = await lifecycle.refresh_if_required()

        self.assertEqual(result.status, CredentialRefreshStatus.FAILED)
        self.assertEqual(client.credential.sessdata, "old_sessdata")

    async def test_serializes_concurrent_refresh_calls(self):
        credential = FakeCredential(refresh_required=True)
        client = FakeClient(credential)
        saved = []
        lifecycle = self._lifecycle(client, saved)

        first, second = await asyncio.gather(
            lifecycle.refresh_if_required(), lifecycle.refresh_if_required()
        )

        self.assertEqual(first.status, CredentialRefreshStatus.REFRESHED)
        self.assertEqual(second.status, CredentialRefreshStatus.NOT_REQUIRED)
        self.assertEqual(credential.refresh_calls, 1)
        self.assertEqual(len(saved), 1)


if __name__ == "__main__":
    unittest.main()
