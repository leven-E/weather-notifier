import requests
import json
import asyncio

class Notifier:
    """
    通知機能の基底クラス
    """
    def send(self, message, file=None):
        pass
        
    async def send_async(self, message, file=None):
        pass

class DiscordNotifier(Notifier):
    """
    Discordを利用した通知クラス
    """
    def __init__(self, webhook_url=None, bot_channel=None):
        self.webhook_url = webhook_url
        self.bot_channel = bot_channel

    def send(self, message, file=None):
        """同期通知用（レガシーなWebhook送信機能）"""
        if not self.webhook_url or self.webhook_url == "YOUR_WEBHOOK_URL_HERE":
            print("Discord Webhook URL is not configured.")
            return

        payload = {
            "content": message
        }
        
        try:
            if file:
                # discord.File 객체에서 bytes 추출
                files = {
                    "file": (file.filename, file.fp.read(), "image/png")
                }
                # When using files, requests expects multipart/form-data. We pass payload in 'payload_json'
                response = requests.post(
                    self.webhook_url,
                    data={"payload_json": json.dumps(payload)},
                    files=files
                )
            else:
                response = requests.post(
                    self.webhook_url,
                    data=json.dumps(payload),
                    headers={'Content-Type': 'application/json'}
                )
            response.raise_for_status()
            print("Notification sent to Discord (Webhook) successfully.")
        except requests.exceptions.RequestException:
            print("Error sending notification to Discord.")

    async def send_async(self, message, file=None):
        """非同期通知用（Discord Bot等から呼ばれることを想定）"""
        if self.bot_channel:
            try:
                if file:
                    await self.bot_channel.send(message, file=file)
                else:
                    await self.bot_channel.send(message)
                print("Notification sent to Discord (Bot Channel) successfully.")
            except Exception as e:
                print(f"Error sending async notification: {e}")
        else:
            # Bot Channelが設定されていない場合はWebhookにフォールバック
            self.send(message)

class TeamsNotifier:
    """Teams Workflows の Webhook に通知文の Adaptive Card を送る。"""

    def __init__(self, webhook_url):
        self.webhook_url = webhook_url

    def send(self, message, *, title="気圧急変のお知らせ", chart_lines=()):
        elements = [
            {"type": "TextBlock", "text": title,
             "size": "medium", "weight": "bolder", "wrap": True},
            {"type": "TextBlock", "text": message, "wrap": True},
        ]
        if chart_lines:
            heading, *rows = chart_lines
            elements.append({"type": "TextBlock", "text": heading, "size": "small", "wrap": True})
            # Markdown が連続する空白を詰めないように、行ごとの桁位置を維持する。
            elements.extend({
                "type": "TextBlock", "text": row.replace(" ", "\u00a0"),
                "fontType": "monospace", "size": "small", "spacing": "none",
            } for row in rows)
        payload = {
            "type": "message",
            "attachments": [{
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.2",
                    "body": elements,
                },
            }],
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > 28 * 1024:
            raise ValueError("Teams 通知が 28 KB を超えています。")

        try:
            response = requests.post(
                self.webhook_url, data=body, headers={"Content-Type": "application/json"},
                timeout=20, allow_redirects=False,
            )
        except requests.RequestException:
            raise RuntimeError("Teams Webhook に接続できませんでした。") from None
        if not 200 <= response.status_code < 300:
            raise RuntimeError(f"Teams Webhook が HTTP {response.status_code} を返しました。")
        return response.status_code


# 将来的なGoogle Homeの実装予定地
class GoogleHomeNotifier(Notifier):
    def __init__(self):
        pass

    def send(self, message):
        pass
