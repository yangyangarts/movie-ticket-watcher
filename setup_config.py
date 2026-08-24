from getpass import getpass
from pathlib import Path
import json


BASE = Path(__file__).resolve().parent
EXAMPLE = BASE / "config.example.json"
TARGET = BASE / "config.json"


def main() -> None:
    config = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    existing = {}
    if TARGET.exists():
        try:
            existing = json.loads(TARGET.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass

    config["dingtalk_webhook"] = existing.get("dingtalk_webhook", "")
    config["dingtalk_secret"] = existing.get("dingtalk_secret", "")
    if config["dingtalk_webhook"] and config["dingtalk_secret"]:
        print("已保留现有钉钉 Webhook 和加签密钥。")
    else:
        print("请输入钉钉机器人的 Webhook 地址：")
        config["dingtalk_webhook"] = input().strip()
        print("请输入钉钉机器人的加签密钥（输入时不会显示）：")
        config["dingtalk_secret"] = getpass("")
    TARGET.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"配置已保存到：{TARGET}")
    print("下一步可以运行：python watcher.py --test-notification")


if __name__ == "__main__":
    main()
