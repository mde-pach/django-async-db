from django.urls import path

from . import views

urlpatterns = [
    path("books", views.books),
    path("counts", views.counts),
    path("best", views.best),
    path("best-sync", views.best_sync),
    path("slow", views.slow),
]
