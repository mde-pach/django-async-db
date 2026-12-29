from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100)


class Book(models.Model):
    title = models.CharField(max_length=100)
    author = models.ForeignKey(Author, models.CASCADE)
    sold = models.IntegerField(default=0)


class Sale(models.Model):
    book = models.ForeignKey(Book, models.CASCADE)
