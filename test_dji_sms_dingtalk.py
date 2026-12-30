import base64
import hashlib
import hmac
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import dji_sms_dingtalk as app


def sms(text, state=3, data=b""):
    return {
        "Text": text,
        "Number": "10010",
        "Timestamp": "2026-10-23T12:34:56+08:00",
        "State": state,
        "Data": data,
    }


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.sent = []
        self.messages = {"/1": sms("历史短信")}
        self.owner = ":1.1"
        self.reader = patch.object(
            app, "read_sms", side_effect=lambda bus, owner, p: self.messages[p]
        )
        self.listing = patch.object(
            app, "inbox", side_effect=lambda bus: (self.owner, "/modem", list(self.messages))
        )
        self.reader.start()
        self.listing.start()
        self.addCleanup(self.reader.stop)
        self.addCleanup(self.listing.stop)
        self.relay = app.Relay(self.db, self.sent.append)
        self.relay.poll(None)

    def test_all_incoming_skip_history_and_outbox(self):
        self.messages.update(
            {
                "/2": sms("验证码 123456"),
                "/3": sms("套餐变更\n已生效"),
                "/4": sms("已发送", state=5),
                "/5": sms("", data=b"\x00\xff"),
            }
        )
        for _ in range(5):
            self.relay.poll(None)
        header = "【短信】10010\n\n"
        footer = "\n\n2026-10-23 12:34:56\n香橙派 · 大疆4G"
        self.assertEqual(
            self.sent,
            [
                header + "验证码 123456" + footer,
                header + "套餐变更\n已生效" + footer,
                header + "二进制短信（Base64 编码）\nAP8=" + footer,
            ],
        )
        self.assertNotIn("123456", "".join(self.db.iterdump()))

    def test_same_second_duplicates_and_restart_with_new_paths(self):
        self.messages.update({"/2": sms("到账提醒"), "/3": sms("到账提醒")})
        self.relay.poll(None)
        self.relay.poll(None)
        self.owner = ":1.2"
        self.messages = {"/4": sms("到账提醒"), "/5": sms("到账提醒"), "/6": sms("停机期间收到")}
        relay = app.Relay(self.db, self.sent.append)
        for _ in range(3):
            relay.poll(None)
        self.assertEqual([s.split("\n\n")[1] for s in self.sent], ["到账提醒", "停机期间收到"])

    def test_same_text_different_sender_or_timestamp(self):
        self.messages["/2"] = sms("通知")
        self.messages["/3"] = dict(sms("通知"), Number="10086")
        self.messages["/4"] = dict(sms("通知"), Timestamp="2026-10-23T12:34:57+08:00")
        for _ in range(3):
            self.relay.poll(None)
        self.assertEqual(
            [s.splitlines()[0] for s in self.sent],
            ["【短信】10010", "【短信】10086", "【短信】10010"],
        )
        self.assertIn("2026-10-23 12:34:57", self.sent[-1])

    def test_upgrade_keeps_most_advanced_copy(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE progress (id BLOB PRIMARY KEY, parts INTEGER)")
        db.execute("PRAGMA user_version=1")
        self.messages = {"/37": sms("长短信" * 650), "/38": sms("长短信" * 650)}
        original = "大疆短信\n发件人：10010\n时间：2026-10-23T12:34:56+08:00\n\n" + "长短信" * 650
        digest = hashlib.sha256(original.encode()).digest()
        for index in range(2):
            db.execute(
                "INSERT INTO progress VALUES (?, ?)", (digest + index.to_bytes(4, "big"), index + 1)
            )
        relay = app.Relay(db, self.sent.append)
        for _ in range(4):
            relay.poll(None)
        self.assertEqual([s.splitlines()[0] for s in self.sent], ["【短信】10010（3/3）"])
        self.assertEqual(self.sent[0].split("\n\n")[1], original[1800:])

    def test_multipart_waits_and_resumes_after_first_chunk(self):
        self.messages["/2"] = sms("尚未收全", state=2)
        self.relay.poll(None)
        self.assertEqual(self.sent, [])
        self.messages["/2"] = sms("长短信" * 650)
        self.relay.poll(None)
        self.assertEqual(len(self.sent), 1)
        relay = app.Relay(self.db, self.sent.append)
        for _ in range(3):
            relay.poll(None)
        self.assertEqual(
            [s.splitlines()[0] for s in self.sent],
            ["【短信】10010（1/3）", "【短信】10010（2/3）", "【短信】10010（3/3）"],
        )
        text = "".join(s.split("\n\n")[1] for s in self.sent)
        self.assertEqual(text, "长短信" * 650)

    def test_failed_push_does_not_block_other_messages(self):
        self.messages.update({"/2": sms("第一条"), "/3": sms("第一条"), "/4": sms("第二条")})
        with patch.object(app.time, "monotonic", return_value=10) as clock:
            with (
                patch.object(self.relay, "deliver", side_effect=app.Unavailable),
                self.assertRaises(app.Unavailable),
            ):
                self.relay.poll(None)
            self.relay.poll(None)
            self.relay.poll(None)
            clock.return_value = 41
            self.relay.poll(None)
        self.assertEqual([s.split("\n\n")[1] for s in self.sent], ["第二条", "第一条"])

    def test_interrupted_first_scan_never_replays_history(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.messages["/2"] = sms("另一条旧短信")
        relay = app.Relay(db, self.sent.append)
        with (
            patch.object(app, "read_sms", side_effect=[self.messages["/1"], OSError]),
            self.assertRaises(OSError),
        ):
            relay.poll(None)
        relay = app.Relay(db, self.sent.append)
        relay.poll(None)
        self.messages["/3"] = sms("新短信")
        relay.poll(None)
        self.assertEqual([s.split("\n\n")[1] for s in self.sent], ["新短信"])


class InboxTests(unittest.TestCase):
    @patch.object(app, "is_dji", side_effect=lambda path: path == "dji")
    def test_only_use_ready_dji_modem(self, _):
        bus = Mock()
        bus.get_name_owner.return_value = ":1.2"
        devices = {
            "/0": {
                app.MODEM: {"Device": "other", "State": 11},
                app.MESSAGING: {"Messages": ["/private"]},
            },
            "/7": {app.MODEM: {"Device": "dji", "State": 5}},
        }
        bus.get_object.return_value.GetManagedObjects.return_value = devices
        with self.assertRaises(app.Unavailable):
            app.inbox(bus)
        devices["/7"][app.MODEM]["State"] = 11
        with self.assertRaises(app.Unavailable):
            app.inbox(bus)
        devices["/7"][app.MESSAGING] = {"Messages": ["/inbox"]}
        self.assertEqual(app.inbox(bus), (":1.2", "/7", ["/inbox"]))


class DingTalkTests(unittest.TestCase):
    @patch.object(app.http.client, "HTTPSConnection")
    def test_signed_text_request(self, connection):
        token = app.robot_token("https://oapi.dingtalk.com/robot/send?access_token=example")
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"errcode":0}'
        with patch.object(app.time, "time_ns", return_value=1000000000):
            app.send(token, "sample", "大疆短信\n正文")
        method, url, body, _ = connection.return_value.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(urlsplit(url).path, "/robot/send")
        expected = hmac.new(b"sample", b"1000\nsample", hashlib.sha256).digest()
        self.assertEqual(
            parse_qs(urlsplit(url).query),
            {
                "access_token": ["example"],
                "timestamp": ["1000"],
                "sign": [base64.b64encode(expected).decode()],
            },
        )
        self.assertEqual(
            json.loads(body),
            {"msgtype": "text", "text": {"content": "大疆短信\n正文"}, "at": {"isAtAll": True}},
        )

    @patch.object(app.http.client, "HTTPSConnection")
    def test_rejection_or_invalid_response_never_exposes_content(self, connection):
        response = connection.return_value.getresponse.return_value
        for status, data in [
            (200, b'{"errcode":310000,"errmsg":"private"}'),
            (302, b""),
            (200, b"private"),
            (200, b"{}"),
        ]:
            response.status = status
            response.read.return_value = data
            with self.assertRaises(app.Unavailable) as error:
                app.send("private", "", "private")
            self.assertNotIn("private", str(error.exception))


if __name__ == "__main__":
    unittest.main()
