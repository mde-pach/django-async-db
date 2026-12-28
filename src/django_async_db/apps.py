from django.apps import AppConfig


class DjangoAsyncDB(AppConfig):
    name = __package__ or ""
    verbose_name = "Django async DB"

    def ready(self) -> None:
        from .scopes import install

        install()
