import os

import django

os.environ["DJANGO_SETTINGS_MODULE"] = "settings"
django.setup()
from django.core.management import call_command
from shop.models import Author, Book

call_command("migrate", run_syncdb=True, verbosity=0)
authors = Author.objects.bulk_create([Author(name=f"Author {number}") for number in range(100)])
authors = [*Author.objects.all()]
Book.objects.bulk_create([Book(title=f"Book {number}", author=authors[number % 100]) for number in range(1000)])
assert Book.objects.count() == 1000
