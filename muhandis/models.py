"""Муҳандис AI суҳбатлари. ``Chat.api`` — Claude'га юбориладиган тарих (асл блоклар: thinking, tool_use,
tool_result — ўзгартирилмай қайта юборилади). ``Message`` — фойдаланувчига кўрсатиладиган қисм."""
import uuid
from pathlib import Path

from django.conf import settings
from django.db import models


class Chat(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    title = models.CharField(max_length=200, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True, db_index=True)
    api = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-updated"]

    def __str__(self):
        return self.title or "Янги суҳбат"  # i18n: ok

    @property
    def dir(self) -> Path:
        return Path(settings.MEDIA_ROOT) / "muhandis" / str(self.owner_id) / str(self.id)


class Message(models.Model):
    class Role(models.TextChoices):
        USER = "user"
        ASSISTANT = "assistant"

    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=Role.choices)
    text = models.TextField(blank=True)
    cards = models.JSONField(default=list, blank=True)  # асбоб натижалари: [{"icon", "title", "lines", "url", "link"}]
    files = models.JSONField(default=list, blank=True)  # [{"id", "name", "size"}]
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "id"]


class Attachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name="attachments")
    name = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField(default=0)
    path = models.CharField(max_length=500)  # Chat.dir га нисбатан
    used = models.BooleanField(default=False)  # нархлашга берилди
    created = models.DateTimeField(auto_now_add=True)

    @property
    def abs(self) -> Path:
        return self.chat.dir / self.path
