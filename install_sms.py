"""从电脑通过 SSH 安装；机器人凭据只在板端的交互终端输入。"""

import argparse
import getpass
import importlib.util
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SERVICE = "dji-sms-dingtalk.service"
SCRIPT = "dji_sms_dingtalk.py"
CONFIG = Path("/etc/dji-sms-dingtalk.conf")


def credentials():
    value = getpass.getpass("钉钉机器人完整地址或访问令牌（输入隐藏）：").strip()
    prefix = "https://oapi.dingtalk.com/robot/send?access_token="
    token = value.removeprefix(prefix).split("&", 1)[0]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", token):
        sys.exit("钉钉机器人地址或令牌格式有误，未安装。")
    secret = getpass.getpass("加签密钥（输入隐藏，未开启加签时直接回车）：").strip()
    if secret and not re.fullmatch(r"SEC[a-zA-Z0-9_-]+", secret):
        sys.exit("加签密钥格式有误，未安装。")
    return f"DD_BOT_TOKEN={token}\nDD_BOT_SECRET={secret}\n"


def install(program, unit, check_only):
    if not sys.stdin.isatty():
        sys.exit("请在交互终端内运行。")
    if importlib.util.find_spec("dbus") is None:
        if check_only:
            sys.exit("缺少 python3-dbus，请先安装该软件包。")
        subprocess.run(["apt-get", "install", "python3-dbus"], check=True)
    print("正在检查大疆模块和短信接口，不会显示短信内容。", flush=True)
    subprocess.run([sys.executable, "-I", "-c", program, "--check"], check=True)
    if check_only:
        return

    os.umask(0o077)
    settings = None
    if CONFIG.exists():
        print("沿用已有机器人配置，不覆盖密钥。")
    else:
        settings = credentials()
    print("将启用开机转发，所有新收短信（含号码、验证码和完整正文）均会发到该群。")
    if input("确认仅自己可见并启用服务？[y/N] ").strip().lower() != "y":
        sys.exit("已取消，未写入服务或配置。")
    if settings:
        with CONFIG.open("x", encoding="utf-8") as stream:
            stream.write(settings)
    for path, text, mode in (
        ("/usr/local/sbin/" + SCRIPT, program, "755"),
        ("/etc/systemd/system/" + SERVICE, unit, "644"),
    ):
        subprocess.run(["install", "-m", mode, "/dev/stdin", path], input=text.encode(), check=True)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SERVICE], check=True)
    subprocess.run(["systemctl", "restart", SERVICE], check=True)
    subprocess.run(["systemctl", "is-active", SERVICE], check=True)
    print("服务已启动。请用一条普通短信验证群内收件。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="香橙派登录用户名@地址")
    parser.add_argument("--check", action="store_true", help="只检查模块，不安装或发送")
    args = parser.parse_args()
    here = Path(__file__).resolve()
    program = here.with_name(SCRIPT).read_text(encoding="utf-8")
    unit = here.with_name(SERVICE).read_text(encoding="utf-8")
    # 通过同一条加密连接传送本地源码和启动配置，标准输入留给交互提示。
    source = here.read_text(encoding="utf-8")
    command = shlex.join(
        [
            "sudo",
            "/usr/bin/python3",
            "-I",
            "-c",
            source,
            program,
            unit,
            "check" if args.check else "install",
        ]
    )
    sys.exit(subprocess.call(["ssh", "-t", "--", args.target, command]))


if __name__ == "__main__":
    try:
        if "__file__" in globals():
            main()
        else:
            install(sys.argv[1], sys.argv[2], sys.argv[3] == "check")
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc.cmd[0]} 执行失败，退出码 {exc.returncode}。")
    except KeyboardInterrupt:
        sys.exit("操作已中断。")
