"""CLI 入口：启动 VPS 云笔记服务，或生成安全的 PBKDF2 密码哈希。"""

from __future__ import annotations

import argparse
import getpass
import secrets
from pathlib import Path

from .app import FocusCloudServer
from .auth import hash_password


def main() -> int:
    parser = argparse.ArgumentParser(description="Focus Cloud — 自托管云笔记 & ToDo 同步服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（配合 Nginx/Caddy 反代建议保持 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8787, help="监听端口（默认 8787）")
    parser.add_argument("--data-dir", type=Path, default=Path("cloud_data"), help="SQLite 与备份导出目录")
    parser.add_argument("--hash-password", action="store_true", help="交互生成安全密码哈希与随机 API 验签密钥")
    args = parser.parse_args()

    if args.hash_password:
        pwd = getpass.getpass("请输入网页登录密码: ")
        pwd2 = getpass.getpass("请再次确认密码: ")
        if not pwd or pwd != pwd2:
            print("两次输入不一致或为空。")
            return 1
        print("\n请将以下两行写入 VPS 环境变量文件（不要提交到 Git）：")
        print(f"FOCUS_CLOUD_PASSWORD_HASH={hash_password(pwd)}")
        print(f"FOCUS_CLOUD_API_SECRET={secrets.token_hex(32)}")
        return 0

    server = FocusCloudServer(host=args.host, port=args.port, data_dir=args.data_dir)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
