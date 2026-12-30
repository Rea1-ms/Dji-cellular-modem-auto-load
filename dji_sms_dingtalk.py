#!/usr/bin/python3
"""将大疆一代模块收到的短信转发到自己的钉钉群。"""

import argparse
import base64
import hashlib
import hmac
import http.client
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

MM = "org.freedesktop.ModemManager1"
MODEM = MM + ".Modem"
MESSAGING = MODEM + ".Messaging"
ENABLED = 6
RECEIVING = 2
RECEIVED = 3
PART_SIZE = 900  # 为 UTF-8 编码和分段标题留出余量
INTERVAL = 4  # 钉钉自定义机器人每分钟最多 20 条


class Unavailable(Exception):
    pass


def is_dji(device):
    path = Path(device)
    try:
        return (path / "idVendor").read_text().strip() == "2ca3" and (
            path / "idProduct"
        ).read_text().strip() == "4006"
    except FileNotFoundError:
        return False


def inbox(bus):
    # 固定本轮的总线连接名，避免服务重启后对象编号从零开始复用。
    owner = bus.get_name_owner(MM)
    root = bus.get_object(owner, "/org/freedesktop/ModemManager1", introspect=False)
    objects = root.GetManagedObjects(dbus_interface="org.freedesktop.DBus.ObjectManager")
    devices = [
        (path, obj)
        for path, obj in objects.items()
        if MODEM in obj and is_dji(obj[MODEM]["Device"])
    ]
    if len(devices) != 1:
        raise Unavailable("需要连接一个大疆一代模块。")
    path, obj = devices[0]
    if obj[MODEM]["State"] < ENABLED or MESSAGING not in obj:
        raise Unavailable("模块尚未就绪或未提供短信接口。")
    return owner, path, obj[MESSAGING]["Messages"]


def read_sms(bus, owner, path):
    sms = bus.get_object(owner, path, introspect=False)
    return sms.GetAll(
        MM + ".Sms", dbus_interface="org.freedesktop.DBus.Properties", byte_arrays=True
    )


def robot_token(value):
    value = value.strip()
    if value.startswith("https://oapi.dingtalk.com/robot/send?"):
        value = parse_qs(urlsplit(value).query).get("access_token", [""])[0]
    if not value or any(c in value for c in ":/?&=\n\r "):
        raise ValueError("请设置 DD_BOT_TOKEN，可填写完整的钉钉机器人地址。")
    return value


def send(token, secret, content):
    # 与青龙 sample/notify.py 中的 dingding_bot 使用相同的参数和加签方式。
    params = {"access_token": token}
    if secret:
        timestamp = str(time.time_ns() // 1_000_000)
        digest = hmac.digest(secret.encode(), f"{timestamp}\n{secret}".encode(), "sha256")
        params.update(timestamp=timestamp, sign=base64.b64encode(digest).decode())
    body = json.dumps(
        {"msgtype": "text", "text": {"content": content}, "at": {"isAtAll": True}},
        ensure_ascii=False,
    ).encode()
    conn = http.client.HTTPSConnection("oapi.dingtalk.com", timeout=10)
    try:
        conn.request(
            "POST",
            "/robot/send?" + urlencode(params),
            body,
            {"Content-Type": "application/json;charset=utf-8"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise Unavailable(f"钉钉请求失败，状态码 {response.status}。")
        result = json.loads(response.read())
        code = result.get("errcode") if isinstance(result, dict) else None
        if type(code) is not int or code != 0:
            raise Unavailable(f"钉钉拒绝消息，错误码 {code if type(code) is int else '未知'}。")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # 异常、响应正文和请求地址可能包含密钥或短信内容。
        raise Unavailable(f"钉钉连接或响应异常（{type(exc).__name__}）。") from None
    finally:
        conn.close()


def message(sms):
    text = sms["Text"]
    if sms["Data"]:
        text = "二进制短信（Base64 编码）\n" + base64.b64encode(bytes(sms["Data"])).decode()
    return text


def notification(sms, text, offset, count):
    stamp = sms["Timestamp"][:19].replace("T", " ") or "时间未知"
    part = f"（{offset + 1}/{count}）" if count > 1 else ""
    return f"【短信】{sms['Number']}{part}\n\n{text}\n\n{stamp}\n香橙派 · 大疆4G"


class Relay:
    def __init__(self, db, deliver):
        self.db = db
        self.deliver = deliver
        self.db.execute("CREATE TABLE IF NOT EXISTS progress (id BLOB PRIMARY KEY, parts INTEGER)")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        self.initial = version == 0
        if version == 1:
            # 旧版摘要末尾有四字节的副本序号。保留各副本中已成功发送的最大段数。
            with db:
                db.execute(
                    "INSERT INTO progress SELECT substr(id, 1, 32), max(parts) "
                    "FROM progress WHERE length(id)=36 GROUP BY substr(id, 1, 32)"
                )
                db.execute("DELETE FROM progress WHERE length(id)=36")
                db.execute("PRAGMA user_version=2")
        self.done = set()
        self.retry = {}
        self.snapshot = None

    def poll(self, bus):
        owner, modem, paths = inbox(bus)
        if self.snapshot != (owner, modem):
            self.snapshot = owner, modem
            self.done.clear()
            self.retry.clear()
        active = set(paths)
        if self.done == active and not self.initial:
            return
        self.done.intersection_update(active)
        if self.retry:
            now = time.monotonic()
            self.retry = {digest: until for digest, until in self.retry.items() if until > now}
        # 首轮基线必须一次提交。读取中断时不能把部分旧短信当成新短信。
        completed = set()
        with self.db:
            for key in paths:
                if key in self.done:
                    continue
                sms = read_sms(bus, owner, key)
                if sms["State"] != RECEIVED:
                    if sms["State"] != RECEIVING:
                        completed.add(key)
                    continue
                content = message(sms)
                # 旧版将标题一起计入摘要和分段长度，升级后继续沿用原进度。
                legacy = f"大疆短信\n发件人：{sms['Number']}\n时间：{sms['Timestamp']}\n\n"
                fingerprint = hashlib.sha256((legacy + content).encode()).digest()
                if fingerprint in self.retry:
                    continue
                count = (len(legacy) + len(content) + PART_SIZE - 1) // PART_SIZE
                if self.initial:
                    self.save(fingerprint, count)
                    completed.add(key)
                    continue
                row = self.db.execute(
                    "SELECT parts FROM progress WHERE id=?", (fingerprint,)
                ).fetchone()
                offset = row[0] if row else 0
                if offset >= count:
                    completed.add(key)
                    continue
                start = offset * PART_SIZE - len(legacy)
                part = content[max(0, start) : start + PART_SIZE]
                try:
                    self.deliver(notification(sms, part, offset, count))
                except Unavailable:
                    self.retry[fingerprint] = time.monotonic() + 30
                    raise
                self.save(fingerprint, offset + 1)
                if offset + 1 == count:
                    completed.add(key)
                break  # 每次轮询最多发一条。
            if self.initial:
                self.db.execute("PRAGMA user_version=2")
        if self.initial:
            print("短信接口已就绪，已跳过历史短信。")
            self.initial = False
        self.done.update(completed)

    def save(self, fingerprint, parts):
        self.db.execute("INSERT OR REPLACE INTO progress VALUES (?, ?)", (fingerprint, parts))


def main():
    import dbus

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查短信接口，不发送消息")
    args = parser.parse_args()
    bus = dbus.SystemBus()
    if args.check:
        try:
            owner, _, paths = inbox(bus)
            received = sum(read_sms(bus, owner, p)["State"] == RECEIVED for p in paths)
        except (Unavailable, dbus.DBusException, OSError) as exc:
            sys.exit(str(exc) if isinstance(exc, Unavailable) else "无法读取模块短信接口。")
        print(f"大疆模块短信接口可用，已完整接收 {received} 条。未向钉钉发送消息。")
        return

    try:
        token = robot_token(os.environ.get("DD_BOT_TOKEN", ""))
    except ValueError as exc:
        sys.exit(str(exc))
    secret = os.environ.get("DD_BOT_SECRET", "").strip()
    state = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/dji-sms-dingtalk"))
    db = sqlite3.connect(state / "progress.sqlite3")
    relay = Relay(db, lambda content: send(token, secret, content))
    print("已启动大疆短信转发。")
    previous_error = None
    while True:
        try:
            relay.poll(bus)
            error = None
        except Unavailable as exc:
            error = str(exc)
        except (dbus.DBusException, OSError):
            error = "读取大疆模块失败。"
        if error and error != previous_error:
            print(error, "稍后重试。", file=sys.stderr)
        previous_error = error
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
