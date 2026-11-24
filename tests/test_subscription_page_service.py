import ast
import asyncio
import logging
import sys
import types
import unittest
from pathlib import Path

PROJECT_PARENT = str(Path(__file__).resolve().parents[1].parent)
if PROJECT_PARENT not in sys.path:
    sys.path.insert(0, PROJECT_PARENT)


def _install_astrbot_stubs() -> None:
    """允许在未安装 AstrBot SDK 的本地环境中测试纯业务校验。"""
    qrcode = sys.modules.get("qrcode")
    if qrcode is None or not hasattr(qrcode, "__path__"):
        qrcode = types.ModuleType("qrcode")
        qrcode.__path__ = []
        qrcode.QRCode = object
        constants = types.ModuleType("qrcode.constants")
        constants.ERROR_CORRECT_L = 1
        qrcode.constants = constants
        sys.modules["qrcode"] = qrcode
        sys.modules["qrcode.constants"] = constants

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    api.logger = logging.getLogger("test")
    star = types.ModuleType("astrbot.api.star")

    class StarTools:
        @staticmethod
        def get_data_dir(plugin_name: str) -> str:
            return "/tmp"

    star.StarTools = StarTools
    api_all = types.ModuleType("astrbot.api.all")
    fake_client_module = types.ModuleType(
        "astrbot_plugin_bilibili.bili_client"
    )
    fake_client_module.BiliClient = object
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.star": star,
            "astrbot.api.all": api_all,
            "astrbot_plugin_bilibili.bili_client": fake_client_module,
        }
    )


try:
    from astrbot_plugin_bilibili.services.subscription_page_service import (
        SubscriptionPageService,
    )
except ModuleNotFoundError as exc:
    if not exc.name.startswith("astrbot"):
        raise
    _install_astrbot_stubs()
    from astrbot_plugin_bilibili.services.subscription_page_service import (
        SubscriptionPageService,
    )

from astrbot_plugin_bilibili.core.models import SubscriptionRecord
from astrbot_plugin_bilibili.services.subscription_service import (
    SubscriptionApplyResult,
)


class FakeDataManager:
    def __init__(self):
        self.subscriptions = {}

    def get_all_subscriptions(self):
        return self.subscriptions

    def get_subscription(self, umo, uid):
        return next(
            (item for item in self.subscriptions.get(umo, []) if item.uid == uid),
            None,
        )

    async def remove_subscription(self, umo, uid):
        record = self.get_subscription(umo, uid)
        if not record:
            return False
        self.subscriptions[umo].remove(record)
        if not self.subscriptions[umo]:
            del self.subscriptions[umo]
        return True

    async def remove_all_exact(self, umo):
        if umo not in self.subscriptions:
            return False
        del self.subscriptions[umo]
        return True


class FakeSubscriptionService:
    def __init__(self, data_manager):
        self.data_manager = data_manager
        self.calls = []

    async def add_or_update(self, umo, uid, filter_types, filter_regex, live_atall, **kwargs):
        self.calls.append((umo, uid, filter_types, filter_regex, live_atall, kwargs))
        record = self.data_manager.get_subscription(umo, uid)
        if record is None:
            record = SubscriptionRecord(uid=uid)
            self.data_manager.subscriptions.setdefault(umo, []).append(record)
            updated = False
        else:
            updated = True
        record.filter_types = list(filter_types)
        record.filter_regex = list(filter_regex)
        record.live_atall = live_atall
        record.at_all = kwargs["at_all"]
        users = set(record.at_sub_users)
        users.update(kwargs["add_sub_users"] or [])
        users.difference_update(kwargs["rm_sub_users"] or [])
        record.at_sub_users = sorted(users)
        return SubscriptionApplyResult(record=record, updated=updated, initialized=False)

    async def remove(self, umo, uid):
        return await self.data_manager.remove_subscription(umo, uid)

    async def remove_all_for_session(self, umo):
        return await self.data_manager.remove_all_exact(umo)


class SubscriptionPageMarkupTests(unittest.TestCase):
    def test_live_payload_builder_is_instance_method(self):
        """自定义头像依赖 listener 实例，避免直播推送触发 NameError。"""
        source = (Path(__file__).resolve().parents[1] / "services/listener.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        method = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "build_live_payload"
        )
        self.assertEqual(method.args.args[0].arg, "self")
        self.assertFalse(
            any(
                isinstance(decorator, ast.Name) and decorator.id == "staticmethod"
                for decorator in method.decorator_list
            )
        )

    def test_page_assets_use_rewritable_relative_paths(self):
        """Page 资源应保持独立文件，并通过相对路径由 AstrBot 重写。"""
        root = Path(__file__).resolve().parents[1] / "pages/subscription-manager"
        html = (root / "index.html").read_text(encoding="utf-8")
        css = (root / "style.css").read_text(encoding="utf-8")
        app = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn('href="./style.css"', html)
        self.assertNotIn("<style>", html)
        self.assertNotIn("让每一条动态，都恰好抵达。", html)
        self.assertIn(".hero p:not(.eyebrow){margin:0;color:#d9ddea;font-size:16px}", css)
        self.assertIn(".hero .eyebrow{color:#ffadc1;font-size:14px}", css)
        self.assertIn("[hidden]{display:none!important}", css)
        self.assertIn(".uid-control input{width:100%;margin-top:6px;padding:0 10px;", css)
        self.assertIn('src="./app.js"', html)
        self.assertIn('id="logo-file"', html)
        self.assertIn('id="upload-logo"', html)
        self.assertIn('bridge.upload(route, file)', app)
        self.assertIn('apiUpload("logo/upload", state.logoFile)', app)
        self.assertIn("await bridge.ready()", app)


class SubscriptionPageServiceTests(unittest.TestCase):
    def setUp(self):
        self.data_manager = FakeDataManager()
        self.subscription_service = FakeSubscriptionService(self.data_manager)
        self.service = SubscriptionPageService(
            self.data_manager, self.subscription_service
        )

    def test_parse_input_accepts_long_bilibili_uid(self):
        data = self.service.parse_input(
            {
                "umo": "aiocqhttp:GroupMessage:123",
                "uid": "10000000001",
            }
        )

        self.assertEqual(data.uid, 10000000001)

        serialized = self.service.serialize_record(SubscriptionRecord(uid=data.uid))
        self.assertEqual(serialized["uid"], "10000000001")

    def test_parse_input_accepts_uid_without_application_length_cap(self):
        data = self.service.parse_input(
            {
                "umo": "aiocqhttp:GroupMessage:123",
                "uid": "1" * 21,
            }
        )

        self.assertEqual(data.uid, int("1" * 21))

    def test_parse_input_accepts_supported_filters_and_normalizes_lists(self):
        data = self.service.parse_input(
            {
                "umo": "aiocqhttp:GroupMessage:123",
                "uid": "42",
                "filter_types": ["video", "video", "live_end"],
                "filter_regex": ["抽奖", "抽奖", "新作"],
                "live_atall": True,
                "at_all": False,
                "at_sub_users": ["1", 2, "1"],
            }
        )

        self.assertEqual(data.uid, 42)
        self.assertEqual(data.filter_types, ["video", "live_end"])
        self.assertEqual(data.filter_regex, ["抽奖", "新作"])
        self.assertEqual(data.at_sub_users, ["1", "2"])

    def test_parse_input_rejects_unknown_filter_type(self):
        with self.assertRaisesRegex(ValueError, "不支持的过滤类型"):
            self.service.parse_input(
                {
                    "umo": "aiocqhttp:GroupMessage:123",
                    "uid": 42,
                    "filter_types": ["DYNAMIC_TYPE_AV"],
                }
            )

    def test_parse_input_rejects_invalid_regex(self):
        with self.assertRaisesRegex(ValueError, "无效的正则表达式"):
            self.service.parse_input(
                {
                    "umo": "aiocqhttp:GroupMessage:123",
                    "uid": 42,
                    "filter_regex": ["["],
                }
            )

    def test_list_subscriptions_returns_session_summary(self):
        self.data_manager.subscriptions = {
            "qq:GroupMessage:1": [
                SubscriptionRecord(uid=1, is_live=True),
                SubscriptionRecord(uid=2),
            ],
            "qq:FriendMessage:2": [SubscriptionRecord(uid=3)],
        }

        result = self.service.list_subscriptions()

        self.assertEqual(result["summary"], {
            "session_count": 2,
            "subscription_count": 3,
            "live_count": 1,
        })
        self.assertEqual(result["sessions"][0]["umo"], "qq:FriendMessage:2")
        self.assertNotIn("recent_ids", result["sessions"][0]["subscriptions"][0])

    def test_save_replaces_specific_reminder_users(self):
        self.data_manager.subscriptions = {
            "qq:GroupMessage:1": [
                SubscriptionRecord(uid=2, at_sub_users=["old", "keep"])
            ]
        }

        result, existed = asyncio.run(
            self.service.save(
                {
                    "umo": "qq:GroupMessage:1",
                    "uid": 2,
                    "filter_types": ["video"],
                    "filter_regex": [],
                    "at_all": True,
                    "live_atall": False,
                    "at_sub_users": ["keep", "new"],
                }
            )
        )

        self.assertTrue(existed)
        self.assertEqual(result.record.at_sub_users, ["keep", "new"])
        kwargs = self.subscription_service.calls[-1][-1]
        self.assertEqual(kwargs["add_sub_users"], ["new"])
        self.assertEqual(kwargs["rm_sub_users"], ["old"])


if __name__ == "__main__":
    unittest.main()
