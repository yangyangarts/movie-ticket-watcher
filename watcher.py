from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse
from urllib.request import Request, urlopen

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


LOGGER = logging.getLogger("movie-ticket-watcher")
# 运行目标固定为上海时区，避免 Windows Python 还要额外安装 tzdata。
SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
DEFAULT_CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


@dataclass(frozen=True)
class Screening:
    key: str
    cinema: str
    movie: str
    date: str
    start_time: str
    language: str
    hall: str
    booking_url: str


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"找不到配置文件：{path}\n"
            f"请先复制 config.example.json 为 config.json，并填写钉钉 Webhook 和加签密钥。"
        )
    config = json.loads(path.read_text(encoding="utf-8"))

    # GitHub Actions 通过 Secrets 注入通知凭据；本地运行仍然使用 config.json。
    webhook = os.getenv("DINGTALK_WEBHOOK")
    secret = os.getenv("DINGTALK_SECRET")
    if webhook:
        config["dingtalk_webhook"] = webhook
    if secret:
        config["dingtalk_secret"] = secret
    return config


def absolute_path(config_path: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else config_path.parent / path


def text(locator: Any) -> str:
    try:
        return " ".join(locator.inner_text().split())
    except Exception:
        return ""


def parse_screenings(
    page: Any,
    config: dict[str, Any],
    cinema_name: str,
    cinema_url: str,
) -> list[Screening]:
    movie_name = config.get("movie_name", "奥德赛")
    hall_keyword = config.get("hall_keyword", "IMAX")
    movie_sections = page.locator(".show-list")
    matches: list[Screening] = []

    for section_index in range(movie_sections.count()):
        section = movie_sections.nth(section_index)
        name = text(section.locator(".movie-name").first)
        if name != movie_name:
            continue

        date_items = section.locator(".date-item")
        date_containers = section.locator(".plist-container")
        count = min(date_items.count(), date_containers.count())
        today = datetime.now(SHANGHAI).date()

        for date_index in range(count):
            screening_date = today + timedelta(days=date_index)
            rows = date_containers.nth(date_index).locator("tbody tr")
            for row_index in range(rows.count()):
                row = rows.nth(row_index)
                start_time = text(row.locator(".begin-time").first)
                language = text(row.locator(".lang").first)
                hall = text(row.locator(".hall").first)
                buy_button = row.locator(".buy-btn").first
                booking_link = row.locator("a.modal-buy-btn").first

                # 猫眼对可购买场次提供 normal 按钮和选座链接；售罄/不可购场次不满足此条件。
                button_class = buy_button.get_attribute("class") or ""
                booking_href = booking_link.get_attribute("href") or ""
                available = "normal" in button_class and bool(booking_href)
                if not available or hall_keyword.lower() not in f"{language} {hall}".lower():
                    continue

                booking_url = urljoin(cinema_url, booking_href)
                key = "|".join(
                    [cinema_name, screening_date.isoformat(), start_time, language, hall, booking_href]
                )
                matches.append(
                    Screening(
                        key=key,
                        cinema=cinema_name,
                        movie=movie_name,
                        date=screening_date.isoformat(),
                        start_time=start_time,
                        language=language,
                        hall=hall,
                        booking_url=booking_url,
                    )
                )

    if not matches:
        if page.get_by_text(movie_name, exact=True).count() == 0:
            raise RuntimeError(
                f"{cinema_name} 页面中没有找到电影《{movie_name}》，"
                "可能是页面被验证拦截或当前没有排片。"
            )
    return matches


def check_maoyan(
    config: dict[str, Any], cinema: dict[str, str], visible: bool = False
) -> list[Screening]:
    configured_chrome = str(config.get("chrome_path", "")).strip()
    # Windows 本地优先复用已安装的 Chrome；Linux 云端使用 Playwright 自带 Chromium。
    chrome_path = configured_chrome or (DEFAULT_CHROME if sys.platform == "win32" else "")
    headless = bool(config.get("headless", True)) and not visible

    with sync_playwright() as playwright:
        launch_options: dict[str, Any] = {"headless": headless}
        if chrome_path:
            launch_options["executable_path"] = chrome_path
        browser = playwright.chromium.launch(**launch_options)
        context = browser.new_context(
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            viewport={"width": 1440, "height": 1000},
        )
        page = context.new_page()
        try:
            page.goto(cinema["url"], wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5_000)
            screenings = parse_screenings(page, config, cinema["name"], cinema["url"])
            LOGGER.info("%s：读取到 %d 个可购 IMAX 场次。", cinema["name"], len(screenings))
            return screenings
        except PlaywrightTimeoutError as exc:
            raise RuntimeError("打开影院页面超时，请检查网络或尝试把 headless 改为 false。") from exc
        finally:
            context.close()
            browser.close()


def load_state(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("screening_keys", []))
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("读取状态文件失败，将重新建立基线：%s", exc)
        return set()


def save_state(path: Path, screenings: list[Screening]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(SHANGHAI).isoformat(),
        "screening_keys": sorted(item.key for item in screenings),
        "screenings": [asdict(item) for item in screenings],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def signed_webhook(webhook: str, secret: str) -> str:
    if not secret:
        return webhook
    timestamp = str(int(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256
    ).digest()
    sign = quote_plus(base64.b64encode(digest).decode("utf-8"))
    separator = "&" if "?" in webhook else "?"
    return f"{webhook}{separator}timestamp={timestamp}&sign={sign}"


def send_dingtalk(config: dict[str, Any], screenings: list[Screening]) -> None:
    webhook = str(config.get("dingtalk_webhook", "")).strip()
    secret = str(config.get("dingtalk_secret", "")).strip()
    if not webhook:
        raise RuntimeError("config.json 中还没有填写 dingtalk_webhook。")

    lines = ["### 发现新的 IMAX 可购场次", ""]
    for item in screenings:
        lines.extend(
            [
                f"- **影院**：{item.cinema}",
                f"- **日期**：{item.date}",
                f"- **时间**：{item.start_time}",
                f"- **版本**：{item.language}",
                f"- **影厅**：{item.hall}",
                f"- [打开购票页面]({item.booking_url})",
                "",
            ]
        )

    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": "发现新的 IMAX 可购场次",
            "text": "\n".join(lines),
        },
        "at": {"isAtAll": False},
    }
    request = Request(
        signed_webhook(webhook, secret),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        body = response.read().decode("utf-8", errors="replace")
    result = json.loads(body)
    if result.get("errcode") != 0:
        raise RuntimeError(f"钉钉发送失败：{result}")


def run_once(config_path: Path, visible: bool = False, test_notification: bool = False) -> None:
    config = load_config(config_path)
    state_path = absolute_path(config_path, config.get("state_file", "state.json"))

    if test_notification:
        send_dingtalk(config, [])
        LOGGER.info("钉钉测试消息已发送。")
        return

    cinemas = config.get("cinemas")
    if not cinemas:
        # 兼容旧版单影院配置，避免用户升级时必须手动迁移。
        cinemas = [{"name": "目标影院", "url": config["cinema_url"]}]

    current: list[Screening] = []
    for cinema in cinemas:
        current.extend(check_maoyan(config, cinema, visible=visible))
    old_keys = load_state(state_path)
    new_items = [item for item in current if item.key not in old_keys]

    if not old_keys:
        LOGGER.info("首次运行，已建立基线：%d 个可购 IMAX 场次。", len(current))
    elif new_items:
        LOGGER.info("发现 %d 个新的可购 IMAX 场次。", len(new_items))
        send_dingtalk(config, new_items)
    else:
        LOGGER.info("没有发现新的可购 IMAX 场次，当前共 %d 个。", len(current))

    save_state(state_path, current)


def main() -> int:
    parser = argparse.ArgumentParser(description="监控猫眼影院的《奥德赛》IMAX 新场次")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--once", action="store_true", help="只检测一次")
    parser.add_argument("--visible", action="store_true", help="显示 Chrome 窗口，便于排查验证页面")
    parser.add_argument("--test-notification", action="store_true", help="只测试钉钉通知")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    config_path = Path(args.config).expanduser().resolve()

    try:
        if args.once or args.test_notification:
            run_once(config_path, visible=args.visible, test_notification=args.test_notification)
            return 0

        config = load_config(config_path)
        interval = max(1, int(config.get("interval_minutes", 5))) * 60
        LOGGER.info("监控已启动，每 %d 分钟检测一次。", interval // 60)
        while True:
            try:
                run_once(config_path, visible=args.visible)
            except Exception:
                LOGGER.exception("本轮检测失败，下一轮继续。")
            time.sleep(interval)
    except KeyboardInterrupt:
        LOGGER.info("监控已停止。")
        return 0
    except Exception as exc:
        LOGGER.error("程序启动失败：%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
