"""Ботни сайтга улаш (серверда бир марта, .env тўлдирилгандан кейин):

    sudo -u narxlash /srv/narxlash/app/deploy/manage.sh tg_webhook          # улаш
    sudo -u narxlash /srv/narxlash/app/deploy/manage.sh tg_webhook --info   # ҳолатини кўриш
    sudo -u narxlash /srv/narxlash/app/deploy/manage.sh tg_webhook --delete # узиш

Telegram ботга келган ҳар хабарни https://<сайт>/tg/hook/ га юборади (сирли сарлавҳа билан)."""
from django.core.management.base import BaseCommand, CommandError

from tgbot import api
from tgbot.services import site_url

COMMANDS = [{"command": "start", "description": "Бот ҳақида"},  # i18n: ok — бот менюси
            {"command": "stop", "description": "Хабарларни ўчириш"},  # i18n: ok
            {"command": "on", "description": "Хабарларни ёқиш"},  # i18n: ok
            {"command": "phone", "description": "Рақамни улашиш"},  # i18n: ok
            {"command": "delphone", "description": "Рақамни ўчириш"}]  # i18n: ok


class Command(BaseCommand):
    help = "Telegram бот webhook'ини улаш / кўриш / узиш"  # i18n: ok

    def add_arguments(self, parser):
        parser.add_argument("--info", action="store_true")
        parser.add_argument("--delete", action="store_true")

    def handle(self, *args, info=False, delete=False, **kw):
        from django.conf import settings
        if not api.enabled():
            raise CommandError("TELEGRAM_BOT_NAME, TELEGRAM_BOT_TOKEN ва TELEGRAM_WEBHOOK_SECRET .env да ёзилмаган")  # i18n: ok
        try:
            if delete:
                api.call("deleteWebhook")
                self.stdout.write("Webhook узилди")  # i18n: ok
                return
            if not info:
                url = site_url() + "/tg/hook/"
                if not url.startswith("https://"):
                    raise CommandError(f"Telegram фақат https манзилга юборади: {url} (SITE_URL ни ёзинг)")  # i18n: ok
                api.call("setWebhook", url=url, secret_token=settings.TELEGRAM_WEBHOOK_SECRET,
                         allowed_updates=["message", "callback_query", "inline_query", "my_chat_member"], drop_pending_updates=True)
                api.call("setMyCommands", commands=COMMANDS)
                self.stdout.write(f"Webhook уланди: {url}")  # i18n: ok
            me = api.call("getMe")
            wh = api.call("getWebhookInfo")
        except api.ApiError as e:
            raise CommandError(f"Telegram: {e}") from None
        self.stdout.write(f"Бот: @{me.get('username')} · webhook: {wh.get('url') or 'йўқ'} · "  # i18n: ok
                          f"кутаётган хабарлар: {wh.get('pending_update_count', 0)}"  # i18n: ok
                          + (f" · охирги хато: {wh['last_error_message']}" if wh.get("last_error_message") else ""))  # i18n: ok
        if me.get("username", "").lower() != settings.TELEGRAM_BOT_NAME.lower():
            self.stdout.write(self.style.WARNING(f"TELEGRAM_BOT_NAME ({settings.TELEGRAM_BOT_NAME}) бот номига мос эмас"))  # i18n: ok
