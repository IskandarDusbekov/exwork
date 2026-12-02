def tg(request):
    """«Telegram орқали кириш» тугмаси фақат бот созланган бўлса кўринади (.env: TELEGRAM_*)."""
    from . import api
    return {"TG_ON": api.enabled()}
